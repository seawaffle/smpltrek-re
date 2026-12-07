"""Time guest functions by their calls: cycles from entry to return, without the interrupts that preempt them.

A breakpoint at each function's entry opens a frame (the entry's B3 is the return address, B15 the stack pointer);
a breakpoint at that return address closes it when the stack pointer matches again. Inclusive cycles exclude the
cycles spent at a deeper interrupt nesting than the entry's (`cpu.interrupt_depth()`), so a hardware interrupt
taken in the middle is not charged to the function. Self cycles are inclusive less the timed functions called
inside. A frame is grouped under the call of the `root` function it ran in (one audio block for
`audio_render_main`).

    timer = CallTimer(cpu, {0xc159ac24: "audio_render_main", 0xc15a9e6c: "audio_track_render"}, root=0xc159ac24)
    timer.run(blocks=200, budget=2_000_000_000)
    print(timer.text())

The emulator charges the CPU's own cycles (issue, pipeline and branch delays, multicycle NOPs, SPLOOP); it charges
nothing for cache misses or bus waits, so neither do these figures. Run on the interpreter: the timer leaves
compiled blocks to the CPU's setting, but breakpoints keep blocks out of the places they are set.
"""
from statistics import mean


class CallTimer:
    def __init__(self, cpu, functions, root, split=None):
        """`split`: {address: function(registers at entry) -> label}; that function's calls are counted under
        "name [label]", for example one row per track from the track argument."""
        self.cpu, self.functions, self.root, self.split = cpu, dict(functions), root, dict(split or {})
        if root not in self.functions:
            raise ValueError("the root function must be one of the timed functions")
        self.frames = []          # open: [address, sp, return, start, deeper-depth cycles at start, depth, children, name]
        self.returns = {}         # return address: open frames waiting on it
        self.blocks = []          # per root call: {name: [inclusive, self, calls]}, plus the root's entry and depth
        self.current = None
        self.unmatched = 0
        self.merged = {}          # entries taken as a repeat of the open frame, by function

    def _deeper(self, depth):
        info = self.cpu.interrupt_depth()
        return sum(info["cycles"][depth + 1:]), info["depth"]

    def _arm(self, address, on):
        if address in self.functions:
            return                # entries stay armed
        self.cpu.breakpoint(address, on)

    def _step_past(self, pc):
        """Execute the packet at a breakpoint once, with that breakpoint off."""
        self.cpu.breakpoint(pc, False)
        start = self.cpu.state()["packets"]
        while True:
            state = self.cpu.run(1)
            if state["pc"] != pc or state["packets"] != start:
                break
        armed = pc in self.functions or self.returns.get(pc)
        if armed:
            self.cpu.breakpoint(pc)
        return state

    def _enter(self, state):
        pc, registers = state["pc"], state["registers"]
        sp, ret = registers["b15"], registers["b3"]
        if self.frames and self.frames[-1][:3] == [pc, sp, ret]:
            self.merged[self.functions[pc]] = self.merged.get(self.functions[pc], 0) + 1
            return                # the same entry again after an interrupt taken before it issued
        deeper, depth = self._deeper(0)
        deeper, depth = self._deeper(depth)
        if pc == self.root:
            self.current = dict(entry=state["cycles"], depth=depth, functions={}, idle=state["idle_cycles"])
            self.blocks.append(self.current)
        name = self.functions[pc]
        if pc in self.split:
            name = f"{name} [{self.split[pc](registers)}]"
        self.frames.append([pc, sp, ret, state["cycles"], deeper, depth, 0, name])
        self.returns[ret] = self.returns.get(ret, 0) + 1
        self.cpu.breakpoint(ret)

    def _leave(self, state):
        pc, sp = state["pc"], state["registers"]["b15"]
        for index in range(len(self.frames) - 1, -1, -1):
            if self.frames[index][2] == pc and self.frames[index][1] == sp:
                break
        else:
            self.unmatched += 1
            return
        while len(self.frames) > index:   # frames above it left without being seen (tail calls) close with it
            address, _, ret, start, deeper, depth, children, name = self.frames.pop()
            now_deeper, _ = self._deeper(depth)
            inclusive = state["cycles"] - start - (now_deeper - deeper)
            if self.frames:
                self.frames[-1][6] += inclusive
            if self.current is not None:
                row = self.current["functions"].setdefault(name, [0, 0, 0])
                row[0] += inclusive; row[1] += inclusive - children; row[2] += 1
            if address == self.root and self.current is not None:
                self.current["preempted"] = now_deeper - deeper   # interrupts taken during the root call
                self.current["idle"] = state["idle_cycles"] - self.current["idle"]
                self.current = None   # calls outside the root belong to no block
            self.returns[ret] -= 1
            if not self.returns[ret]:
                del self.returns[ret]
                self._arm(ret, False)

    def run(self, blocks, budget):
        """Run until `blocks` more calls of the root have returned, or `budget` cycles. Can be called again to add."""
        for address in self.functions:
            self.cpu.breakpoint(address)
        end = self.cpu.cycles() + budget
        target = len(self.blocks) + blocks
        done = lambda: len(self.blocks) - (1 if any(f[0] == self.root for f in self.frames) else 0) >= target
        try:
            while not done():
                remaining = end - self.cpu.cycles()
                if remaining <= 0:
                    break
                state = self.cpu.run(min(remaining, 1_000_000_000))
                if state["status"] == "budget":
                    continue
                if state["status"] != "breakpoint":
                    raise RuntimeError(f'stopped: {state["status"]} at {state["pc"]:#010x}')
                pc = state["pc"]
                if self.returns.get(pc):
                    self._leave(state)
                if pc in self.functions:
                    self._enter(state)
                self._step_past(pc)
        finally:
            for address in list(self.functions) + list(self.returns):
                self.cpu.breakpoint(address, False)
            self.frames.clear(); self.returns.clear()
        if self.blocks and self.functions[self.root] not in self.blocks[-1]["functions"]:
            self.blocks.pop()
        return self.blocks

    def summary(self):
        """{name: {calls a block, inclusive and self cycles a block as min / mean / max}} over the root calls."""
        names = sorted({name for block in self.blocks for name in block["functions"]})
        result = {}
        for name in names:
            rows = [block["functions"].get(name, [0, 0, 0]) for block in self.blocks]
            result[name] = dict(calls=mean(r[2] for r in rows),
                                inclusive=dict(min=min(r[0] for r in rows), mean=mean(r[0] for r in rows), max=max(r[0] for r in rows)),
                                self=dict(min=min(r[1] for r in rows), mean=mean(r[1] for r in rows), max=max(r[1] for r in rows)))
        periods = [b["entry"] - a["entry"] for a, b in zip(self.blocks, self.blocks[1:])]
        extra = {key: dict(min=min(b[key] for b in self.blocks), mean=mean(b[key] for b in self.blocks),
                           max=max(b[key] for b in self.blocks)) for key in ("preempted", "idle") if self.blocks}
        return dict(blocks=len(self.blocks), **extra, period=dict(min=min(periods), mean=mean(periods), max=max(periods)) if periods else None,
                    depths=sorted({b["depth"] for b in self.blocks}), unmatched=self.unmatched, merged=self.merged,
                    functions=result)

    def text(self, cycle_budget=None):
        s = self.summary()
        root = self.functions[self.root]
        lines = [f'{s["blocks"]} calls of {root}; entry interrupt depth {s["depths"]}; unmatched returns {s["unmatched"]}']
        if s["blocks"]:
            lines.append(f'interrupts taken during a call (left out): mean {s["preempted"]["mean"]:,.0f}, max {s["preempted"]["max"]:,}; '
                         f'idle cycles inside: max {s["idle"]["max"]:,}')
        if s["merged"]:
            # An address entered again with the same stack pointer and B3 before its frame closed is a label inside
            # a function (a loop head), not an entry: its cycles run to the enclosing function's return.
            lines.append(f'entered again before returning (not function entries?): {s["merged"]}')
        if s["period"]:
            lines.append(f'period between calls: min {s["period"]["min"]:,} mean {s["period"]["mean"]:,.0f} max {s["period"]["max"]:,}')
        lines.append(f'{"function":44} {"calls":>6} {"incl min":>10} {"incl mean":>10} {"incl max":>10} {"self mean":>10}')
        order = sorted(s["functions"].items(), key=lambda kv: -kv[1]["inclusive"]["mean"])
        for name, row in order:
            i = row["inclusive"]
            lines.append(f'{name:44} {row["calls"]:6.2f} {i["min"]:10,} {i["mean"]:10,.0f} {i["max"]:10,} {row["self"]["mean"]:10,.0f}')
        if cycle_budget:
            r = s["functions"][root]["inclusive"]
            lines.append(f'{root}: {100 * r["mean"] / cycle_budget:.1f}% of a {cycle_budget:,}-cycle block on average, {100 * r["max"] / cycle_budget:.1f}% at most')
        return "\n".join(lines)
