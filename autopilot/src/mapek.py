"""MAPE-K logic: Python port of the Node-RED flow `Autopilot_flows.json`
(tabs Analysis Flow, Planning, Execute). All methods run on the asyncio event-loop thread.
"""
import json
import time


def _fmt(v):
    """Number formatting identical to JavaScript string concatenation (5 -> '5', 0.5 -> '0.5', None -> 'undefined')."""
    if v is None:
        return "undefined"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


class Throttle:
    """Node-RED 'delay' node in rate mode, 1 msg per `seconds`, intermediate messages dropped."""

    def __init__(self, seconds=1.0):
        self.seconds = seconds
        self.last = {}

    def allow(self, key="default"):
        now = time.monotonic()
        if now - self.last.get(key, -1e9) >= self.seconds:
            self.last[key] = now
            return True
        return False


class Autopilot:
    PRIORITY_ORDER = ["Production QC", "Batch QC", "Block Analysis"]
    MACHINES = [
        {"key": "robot", "flag": "robot", "controllable": True},
        {"key": "package_loader", "flag": "load", "controllable": True},
        {"key": "pallet_loader", "flag": "pallet", "controllable": False},
    ]

    def __init__(self, threshold, batch_size, automate, simulator):
        self.initial_threshold = threshold
        self.initial_batch_size = int(batch_size)
        self.simulator = simulator  # Notifier towards the simulator
        self.ml_suggested_speed = None
        self.flow = {}  # Analysis tab flow context (last machine states)
        self.conflict_map = {}  # Planning tab
        self.last_suggestion = None  # Execute tab
        self.is_equal = False
        self.automate = bool(automate)
        self.qc_throttle = Throttle(1.0)  # analysis -> planner
        self.exec_throttle = Throttle(1.0)  # execute -> automate
        self.reset_package_analysis()

    # ───────────────────────── package analysis configuration ─────────────────────────
    def reset_package_analysis(self):
        self.threshold = self.initial_threshold
        self.n_package_to_evaluate = self.initial_batch_size
        self.packages_queue = []
        self.total_good_count = 0
        self.total_scrap_count = 0
        self.ts_start_analysis = 0

    # ───────────────────────── ANALYSIS: quality ─────────────────────────
    def on_area_event(self, pkg, first, second):
        """POST /good_area and /scrap_area are wired to both QC functions, in a different order."""
        for fn in (first, second):
            result = fn(pkg)
            if result:
                self.format_result(result)

    def count_full(self, pkg):
        threshold = self.threshold
        full = pkg.get("full_package") or {}
        if self.ts_start_analysis == 0:
            self.ts_start_analysis = full.get("ts_load_start")
        outcome = full.get("outcome")
        if outcome == "good":
            self.total_good_count += 1
        elif outcome == "scrap":
            self.total_scrap_count += 1
        total = self.total_good_count + self.total_scrap_count
        if total == 0:
            return {"suggestion": "Overall production quality is currently ok", "reduce_speed": False, "pass": True,
                    "topic": "Production QC"}
        good_ratio = self.total_good_count / total
        if good_ratio < threshold and total > 100:
            suggestion = (f"Over {total} packages, it was achieved a quality score of {_fmt(good_ratio)}. "
                          f"Desired threshold is {_fmt(threshold)}. Lower the robot speed to "
                          f"{_fmt(self.ml_suggested_speed)} to increase quality outcome")
            payload = {"suggestion": suggestion, "reduce_speed": True, "pass": False}
        else:
            payload = {"suggestion": "Overall production quality is currently ok", "reduce_speed": False, "pass": True}
        payload["topic"] = "Production QC"
        return payload

    def count_batch(self, pkg):
        n = self.n_package_to_evaluate
        threshold = self.threshold
        self.packages_queue.append(pkg)
        if len(self.packages_queue) <= n:
            return None
        self.packages_queue.pop(0)
        good = bad = 0
        for p in self.packages_queue:
            outcome = (p.get("full_package") or {}).get("outcome")
            if outcome == "good":
                good += 1
            elif outcome == "scrap":
                bad += 1
        good_ratio = good / n
        print(f"batch QC good_ratio={good_ratio}", flush=True)
        if good_ratio < threshold:
            suggestion = (f"The last batch of {n} packages achieved a quality score of {_fmt(good_ratio)}. "
                          f"Desired threshold is {_fmt(threshold)}. Lower the robot speed to "
                          f"{_fmt(self.ml_suggested_speed)} to increase quality outcome")
            payload = {"suggestion": suggestion, "reduce_speed": True, "pass": False}
        else:
            payload = {"suggestion": "Last batch quality ok", "reduce_speed": False, "pass": True}
        payload["topic"] = "Batch QC"
        self.packages_queue = []
        return payload

    def format_result(self, payload):
        msg = {"suggestion": payload.get("suggestion"), "flag_decrease_robot": payload.get("reduce_speed"),
               "pass": payload.get("pass"), "topic": payload.get("topic"),
               "new_robot_speed": self.ml_suggested_speed}
        if self.qc_throttle.allow(msg["topic"]):
            self.planner(msg)

    # ───────────────────────── ANALYSIS: blocking / starving ─────────────────────────
    def block_analysis(self, p):
        f = self.flow
        machine = p.get("machine")
        if machine == "Robot":
            f["robot_status"], f["robot_out_size"], f["robot_speed"] = p.get("status"), p.get("q_out"), p.get("robot_speed")
        if machine == "LoadPallets":
            f["pallet_status"], f["pallet_out_size"], f["pallet_speed"] = p.get("status"), p.get("q_pallet_out_size"), p.get("pallet_speed")
        if machine == "LoadPackage":
            f["package_status"], f["package_out_size"], f["package_speed"] = p.get("status"), p.get("q_load_out_size"), p.get("charger_speed")

        rob_status, rob_out, rob_speed = f.get("robot_status"), f.get("robot_out_size"), f.get("robot_speed")
        pall_status, pall_out, pall_speed = f.get("pallet_status"), f.get("pallet_out_size"), f.get("pallet_speed")
        pack_status, pack_out, pack_speed = f.get("package_status"), f.get("package_out_size"), f.get("package_speed")

        if rob_out is None or pall_out is None or pack_out is None:
            return

        suggestion = "Nothing to report"
        new_robot_speed, new_load_speed = rob_speed, pack_speed
        passed = True
        inc_robot = dec_robot = dec_load = inc_load = False

        if rob_status == "starving":
            if pack_status == "blocked" and pall_status == "producing":
                if pall_speed < rob_speed:  # Case 1
                    dec_robot = True
                    new_robot_speed = pall_speed
                    suggestion = (f"Robot is starving: pallet loader is slower than robot ({_fmt(pall_speed)} vs {_fmt(rob_speed)}). "
                                  f"Put forklifts in eco mode to regulate product arrival. "
                                  f"Decrease speed to {_fmt(new_robot_speed)} to match current pallet throughput.")
                else:  # Case 2
                    suggestion = (f"Robot is starving despite pallet loader speed ({_fmt(pall_speed)}) >= robot speed "
                                  f"({_fmt(rob_speed)}). Possible transient gap or sensor anomaly. No action taken.")
                passed = False
            elif pall_status == "blocked" and pack_status == "producing":
                if pack_speed < rob_speed:  # Case 3
                    inc_load = True
                    new_load_speed = rob_speed
                    suggestion = (f"Robot is starving: package loader is slower than robot ({_fmt(pack_speed)} vs {_fmt(rob_speed)}). "
                                  f"Increase speed to {_fmt(new_load_speed)}.")
                else:  # Case 4
                    suggestion = (f"Robot is starving despite package loader speed ({_fmt(pack_speed)}) >= robot speed "
                                  f"({_fmt(rob_speed)}). Possible transient gap or sensor anomaly. No action taken.")
                passed = False
            elif pack_status == "producing" and pall_status == "producing":
                max_sustainable = min(pack_speed, pall_speed)
                if max_sustainable < rob_speed:  # Case 5
                    dec_robot = True
                    new_robot_speed = max_sustainable
                    if pall_speed < pack_speed:
                        suggestion = (f"Robot is starving: pallet loader speed ({_fmt(pall_speed)}) is the bottleneck. "
                                      f"Decrease speed to {_fmt(new_robot_speed)}. Put forklifts in eco mode to improve product flow.")
                    else:
                        inc_load = True
                        new_load_speed = rob_speed
                        suggestion = (f"Robot is starving: package loader speed ({_fmt(pack_speed)}) is the bottleneck. "
                                      f"decrease robot speed to {_fmt(new_robot_speed)} and increase package loader speed to "
                                      f"{_fmt(new_load_speed)}.")
                else:  # Case 6
                    suggestion = (f"Robot is starving despite both loaders running at or above robot speed ({_fmt(rob_speed)}). "
                                  f"Possible sensor fault or queue imbalance. Manual inspection recommended.")
                passed = False

        elif rob_status == "blocked":
            if pack_status == "blocked" and pall_status == "blocked":  # Case 7
                dec_robot = dec_load = True
                new_robot_speed, new_load_speed = max(0, rob_speed - 1), max(0, pack_speed - 1)
                suggestion = (f"Full pipeline jam: robot blocked downstream, both loader queues full. "
                              f"Decrease robot speed to {_fmt(new_robot_speed)} and package loader speed to "
                              f"{_fmt(new_load_speed)}. Put forklifts in eco mode to slow product arrival.")
                passed = False
            elif pack_status == "blocked" and pall_status == "producing":  # Case 8
                dec_robot = dec_load = True
                new_robot_speed, new_load_speed = max(0, rob_speed - 1), max(0, pack_speed - 1)
                suggestion = (f"Robot blocked downstream and package queue is full. Pallet loader still flowing. "
                              f"Decrease robot speed to {_fmt(new_robot_speed)} and package loader speed to "
                              f"{_fmt(new_load_speed)}. Put forklifts in eco mode to prevent product queue from filling too.")
                passed = False
            elif pall_status == "blocked" and pack_status == "producing":  # Case 9
                dec_robot = dec_load = True
                new_robot_speed, new_load_speed = max(0, rob_speed - 1), max(0, pack_speed - 1)
                suggestion = (f"Robot blocked downstream and pallet queue is full. Package loader still flowing. "
                              f"Decrease robot speed to {_fmt(new_robot_speed)} and package loader speed to "
                              f"{_fmt(new_load_speed)} to prevent package queue from filling too. ")
                passed = False
            elif pack_status == "producing" and pall_status == "producing":  # Case 10
                dec_robot = dec_load = True
                new_robot_speed, new_load_speed = max(1, rob_speed - 1), max(1, pack_speed - 1)
                suggestion = (f"Robot blocked downstream, both loaders still flowing — queues will fill soon. "
                              f"Decrease robot speed to {_fmt(new_robot_speed)} and package loader speed to "
                              f"{_fmt(new_load_speed)}. Put forklifts in eco mode to slow product arrival.")
                passed = False

        elif rob_status == "producing":
            if pack_status == "blocked" and pall_status == "blocked":  # Case 11
                inc_robot = True
                new_robot_speed = pack_speed
                suggestion = (f"Both loader queues are full. Increase speed to {_fmt(new_robot_speed)} to consume input faster. "
                              f"Put forklifts in eco mode to slow product arrival while queues drain.")
                passed = False
            elif pack_status == "blocked" and pall_status == "producing":
                if pall_speed >= pack_speed:  # Case 12
                    inc_robot = True
                    new_robot_speed = pack_speed
                    suggestion = (f"Package queue is full and pallet loader speed ({_fmt(pall_speed)}) >= package loader speed "
                                  f"({_fmt(pack_speed)}). Increase speed to {_fmt(new_robot_speed)} to drain the package queue.")
                else:  # Case 13
                    dec_load = True
                    new_load_speed = pall_speed
                    suggestion = (f"Package queue is full but pallet loader ({_fmt(pall_speed)}) is slower than package loader "
                                  f"({_fmt(pack_speed)}). Decrease speed to {_fmt(new_load_speed)} to match pallet product throughput.")
                passed = False
            elif pall_status == "blocked" and pack_status == "producing":
                if rob_speed < pack_speed:  # Case 14
                    inc_robot = True
                    new_robot_speed = min(pack_speed, pall_speed)
                    suggestion = (f"Pallet queue is full and robot speed ({_fmt(rob_speed)}) < package loader speed "
                                  f"({_fmt(pack_speed)}). Increase speed to {_fmt(new_robot_speed)} to drain the product queue.")
                else:  # Case 15
                    inc_robot = inc_load = True
                    new_robot_speed = new_load_speed = pall_speed
                    suggestion = (f"Pallet queue is full and robot speed ({_fmt(rob_speed)}) >= package loader speed "
                                  f"({_fmt(pack_speed)}). Increase speed to {_fmt(new_robot_speed)}. "
                                  f"Put forklifts in eco mode to slow product arrival if needed.")
                passed = False
            elif pack_status == "producing" and pall_status == "producing":  # Case 16 nominal
                passed = True

        msg = {"suggestion": suggestion, "flag_decrease_load": dec_load, "flag_decrease_robot": dec_robot,
               "flag_increase_load": inc_load, "flag_increase_robot": inc_robot,
               "new_load_speed": new_load_speed, "new_robot_speed": new_robot_speed, "pass": passed,
               "topic": "Block Analysis"}
        if self.qc_throttle.allow("Block Analysis"):
            self.planner(msg)

    # ───────────────────────── PLAN ─────────────────────────
    def planner(self, payload):
        self.conflict_map[payload.get("topic")] = payload
        self.execute(self.resolve_conflict(self.conflict_map))

    def resolve_conflict(self, payload):
        decisions = {}
        any_failed = False
        for section_name in self.PRIORITY_ORDER:
            if section_name not in payload:
                continue
            section = payload.get(section_name) or {}
            if section.get("pass") is True:
                continue
            any_failed = True
            suggestion = section.get("suggestion") or ""
            for m in self.MACHINES:
                if m["key"] in decisions:
                    continue
                inc = section.get("flag_increase_" + m["flag"]) is True
                dec = section.get("flag_decrease_" + m["flag"]) is True
                new_speed = section.get("new_" + m["flag"] + "_speed") or None
                if inc and m["controllable"]:
                    decisions[m["key"]] = {"mode": "increase", "reason": suggestion, "speed": new_speed}
                elif dec and m["controllable"]:
                    decisions[m["key"]] = {"mode": "decrease", "reason": suggestion, "speed": new_speed}
                elif suggestion:
                    decisions[m["key"]] = {"mode": "ok", "reason": suggestion}
            if any(m["controllable"] and m["key"] in decisions and decisions[m["key"]]["mode"] != "ok"
                   for m in self.MACHINES):
                break
        if not any_failed:
            return {"status": "ok"}
        out = {"status": "not ok"}
        for m in self.MACHINES:
            if m["key"] in decisions:
                out[m["key"]] = decisions[m["key"]]
        return out

    # ───────────────────────── EXECUTE ─────────────────────────
    def execute(self, payload):
        if json.dumps(payload, sort_keys=False) == json.dumps(self.last_suggestion, sort_keys=False):
            self.is_equal = True
            return
        self.is_equal = False
        self.last_suggestion = payload
        if self.exec_throttle.allow():
            self.apply(payload)

    def apply(self, payload):
        if not self.automate or not isinstance(payload, dict) or payload.get("status") == "ok":
            return
        for machine, data in payload.items():
            if machine == "status" or not isinstance(data, dict):
                continue
            mode, speed = data.get("mode"), data.get("speed")
            if mode in ("increase", "decrease"):
                path = {"robot": "/robot/speed", "package_loader": "/load/speed"}.get(machine)
                if path:
                    print(f"AUTOPILOT {machine} {mode} -> speed {_fmt(speed)}", flush=True)
                    self.simulator.post(path, {"speed": speed})

    def suggestions(self):
        """GET /suggestions: None means 'nothing new' (Node-RED did not answer at all)."""
        if self.automate or self.is_equal or self.last_suggestion is None:
            return None
        payload = self.last_suggestion
        if payload.get("status") == "ok":
            return {"suggestion": "Line ok"}
        out, last_reason = [], None
        for machine, data in payload.items():
            if machine == "status" or not isinstance(data, dict):
                continue
            mode, reason = data.get("mode"), data.get("reason")
            last_reason = reason
            if mode in ("increase", "decrease"):
                label = " ".join(w[:1].upper() + w[1:] for w in machine.replace("_", " ").split(" "))
                out.append(f"[{label}]: {reason}\n")
        return {"suggestion": "\n".join(out) if out else last_reason}

    def toggle_automate(self):
        self.automate = not self.automate
        print(f"Set automation to: {self.automate}", flush=True)
        return self.automate
