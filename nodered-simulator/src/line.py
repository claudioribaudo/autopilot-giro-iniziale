"""Packaging line simulation: Python port of the Node-RED flow `Simulator_flows.json` (tab Production Line + Status).

All state lives in `self.g`, the equivalent of Node-RED `global` context. Every method runs on the asyncio
event-loop thread, so there is no concurrent access.
"""
import math
import random

from utils import iso, jsround, now_ms, num, parse_iso

# quality curve of the robot: 99% at low speed, 90% at high speed
MIN_Q, MAX_Q, MID_SPEED, STEEPNESS = 0.90, 0.99, 10, 0.3
INSPECTION_MS = 1000  # camera / smartwatch / labeler fixed processing time
STATION_DELAY_MS = 1000


def robot_quality(speed):
    return MIN_Q + (MAX_Q - MIN_Q) / (1 + math.exp(STEEPNESS * (speed - MID_SPEED)))


def power_kw(speed, e_min, e_max, speed_max=20):
    """Exponential consumption: e_min kW at speed 1, e_max kW at speed 20."""
    return e_min * math.pow(e_max / e_min, (speed - 1) / (speed_max - 1))


class Line:
    def __init__(self, initial_config, initial_ready_pallets, notifier):
        self.initial_config = dict(initial_config)
        self.initial_ready_pallets = initial_ready_pallets
        self.notify = notifier
        self.g = {}
        self.line_status = {"initialized": True}
        self.init_globals()

    # ───────────────────────── state ─────────────────────────
    def init_globals(self):
        g = self.g
        for q in ("q_load_out", "q_pallet_out", "q_robot_out", "q_camera_out", "q_watch_out"):
            g[q] = []
        for m in ("load", "loadpallet", "robot", "camera", "watch", "label"):
            g["status_" + m] = "idle"
            g["lock_" + m] = False
        g["ts_blocked_load"] = g["ts_blocked_robot"] = g["ts_starving_robot"] = None
        g["package_counter"] = g["pallet_counter"] = g["n_scrap"] = g["n_good"] = 0
        g["ready_pallets"] = self.initial_ready_pallets
        g["loaded_pallets"] = 0
        g["energy_load_kwh"] = g["energy_pallet_kwh"] = g["energy_robot_kwh"] = 0
        g["config"] = dict(self.initial_config)

    @property
    def cfg(self):
        return self.g["config"]

    def _emit(self, topic, event_log):
        """Equivalent of the 'link in 8 -> build_line_status_payload' branch: last event per topic, used by GET /line."""
        self.line_status[topic] = {
            "case_id": event_log.get("case_id"),
            "activity": event_log.get("activity"),
            "machine": event_log.get("machine"),
            "ts_start": event_log.get("ts_start"),
            "ts_end": event_log.get("ts_end"),
            "duration_ms": event_log.get("duration_ms"),
            "attributes": event_log.get("attributes") or {},
        }

    # ───────────────────────── 1. Load Package ─────────────────────────
    def load_speed(self):
        return max(0.1, self.cfg.get("load_speed") or 5)

    def load_package(self):
        g, cfg = self.g, self.cfg
        max_q = cfg.get("max_queue_size") or 20
        speed = self.load_speed()
        ready_packages = cfg.get("ready_packages", 500)
        processing_ms = jsround(60000 / speed)

        pw = power_kw(speed, 1.0, 3.0)
        energy = pw * (processing_ms / 3600000)
        total = (g["energy_load_kwh"] or 0) + energy
        g["energy_load_kwh"] = total

        def attrs(status):
            a = {"remaining_packages": ready_packages, "charger_speed": speed, "machine_status": status,
                 "power_kw": jsround(pw, 3), "energy_kwh": jsround(energy, 6), "total_energy_load_kwh": jsround(total, 3)}
            if status == "producing":
                a["consumption_note"] = f"energy for this cycle at speed {speed}"
            return a

        if g["lock_load"]:
            if not g["ts_blocked_load"]:
                g["ts_blocked_load"] = now_ms()
            blocked_ms = now_ms() - g["ts_blocked_load"]
            g["status_load"] = "blocked"
            self._emit("load-package", {"case_id": "---", "activity": "Load Package", "machine": "LoadPackage",
                                        "duration_ms": processing_ms, "attributes": attrs("blocked")})
            self.notify.post("/package", {"machine": "LoadPackage", "charger_speed": speed, "status": "blocked",
                                          "duration_ms": blocked_ms, "producing_status": "blocked",
                                          "q_load_out_size": len(g["q_load_out"]), "ts": iso()})
            return

        q_len = len(g["q_load_out"])
        if q_len >= max_q:
            g["lock_load"] = True
            g["ts_blocked_load"] = now_ms()
            g["status_load"] = "blocked"
            self._emit("load-package", {"case_id": "---", "activity": "Load Package", "machine": "LoadPackage",
                                        "duration_ms": processing_ms, "attributes": attrs("blocked")})
            self.notify.post("/package", {"machine": "LoadPackage", "charger_speed": speed, "status": "blocked",
                                          "duration_ms": 0, "producing_status": "blocked",
                                          "q_load_out_size": q_len, "ts": iso()})
            return

        g["ts_blocked_load"] = None
        g["package_counter"] += 1
        ready_packages -= 1
        t0 = now_ms()
        ts_start, ts_end = iso(t0), iso(t0 + processing_ms)
        pkg = {
            "package_id": "PKG-" + str(g["package_counter"]).zfill(5),
            "ts_created": ts_start,
            "ts_load_done": ts_end,
            "charger_speed": speed,
            "machine_status": "producing",
            "load_power_kw": jsround(pw, 3),
            "load_energy_kwh": jsround(energy, 6),
        }
        g["q_load_out"].append(pkg)
        cfg["ready_packages"] = ready_packages
        g["status_load"] = "producing"

        self._emit("load-package", {"case_id": pkg["package_id"], "activity": "Load Package", "machine": "LoadPackage",
                                    "ts_start": ts_start, "ts_end": ts_end, "duration_ms": processing_ms,
                                    "attributes": attrs("producing")})
        self.notify.post("/package", {"machine": "LoadPackage", "status": "producing", "charger_speed": speed,
                                      "ready_packages": ready_packages, "processing_ms": processing_ms,
                                      "q_load_out_size": len(g["q_load_out"]), "ts": ts_start})

    # ───────────────────────── Load Pallets ─────────────────────────
    def pallet_speed(self):
        return max(0.1, self.cfg.get("pallet_speed") or 3)

    def load_pallets(self):
        g, cfg = self.g, self.cfg
        max_q = cfg.get("max_queue_size") or 20
        speed = self.pallet_speed()
        ready_pallets = g["ready_pallets"] or 0
        processing_ms = jsround(60000 / speed)

        pw = power_kw(speed, 1.0, 3.0)
        energy = pw * (processing_ms / 3600000)
        total = (g["energy_pallet_kwh"] or 0) + energy
        g["energy_pallet_kwh"] = total

        def attrs(status):
            return {"pallet_speed": speed, "ready_pallets": ready_pallets, "machine_status": status,
                    "power_kw": jsround(pw, 3), "energy_kwh": jsround(energy, 6),
                    "total_energy_pallet_kwh": jsround(total, 3),
                    "consumption_note": f"energy for this cycle at speed {speed}"}

        def blocked_event():
            self._emit("load-pallets", {"case_id": "---", "activity": "Load Pallets", "machine": "LoadPallets",
                                        "duration_ms": processing_ms, "attributes": attrs("blocked")})

        if g["lock_loadpallet"]:
            g["status_loadpallet"] = "blocked"
            blocked_event()
            self.notify.post("/pallet", {"machine": "LoadPallets", "pallet_speed": speed, "status": "blocked",
                                         "producing_status": "blocked", "duration_ms": 0,
                                         "q_pallet_out_size": len(g["q_pallet_out"]), "ts": iso()})
            return

        q_len = len(g["q_pallet_out"])
        if q_len >= max_q:
            g["lock_loadpallet"] = True
            g["status_loadpallet"] = "blocked"
            blocked_event()
            self.notify.post("/pallet", {"machine": "LoadPallets", "pallet_speed": speed, "status": "blocked",
                                         "producing_status": "blocked", "duration_ms": 0,
                                         "q_pallet_out_size": q_len, "ts": iso()})
            return

        if ready_pallets <= 0:
            g["status_loadpallet"] = "starving"
            self._emit("load-pallets", {"case_id": "---", "activity": "Load Pallets", "machine": "LoadPallets",
                                        "duration_ms": processing_ms, "attributes": attrs("starving")})
            self.notify.post("/pallet", {"machine": "LoadPallets", "pallet_speed": speed, "status": "starving",
                                         "producing_status": "starving", "reason": "no_ready_pallets", "ts": iso()})
            return

        g["pallet_counter"] += 1
        # ready pallets are never consumed (same as the original flow)
        t0 = now_ms()
        ts_start, ts_end = iso(t0), iso(t0 + processing_ms)
        pallet = {
            "pallet_id": "PLT-" + str(g["pallet_counter"]).zfill(5),
            "ts_created": ts_start,
            "ts_load_done": ts_end,
            "pallet_speed": speed,
            "machine_status": "producing",
            "pallet_power_kw": jsround(pw, 3),
            "pallet_energy_kwh": jsround(energy, 6),
        }
        g["q_pallet_out"].append(pallet)
        g["status_loadpallet"] = "producing"
        self._emit("load-pallets", {"case_id": pallet["pallet_id"], "activity": "Load Pallets", "machine": "LoadPallets",
                                    "ts_start": ts_start, "ts_end": ts_end, "duration_ms": processing_ms,
                                    "attributes": attrs("producing")})
        self.notify.post("/pallet", {"machine": "LoadPallets", "status": "producing", "pallet_speed": speed,
                                     "ready_pallets": ready_pallets, "processing_ms": processing_ms,
                                     "q_pallet_out_size": len(g["q_pallet_out"]), "ts": ts_start})

    # ───────────────────────── 2. Robot ─────────────────────────
    def robot_speed(self):
        return max(0.1, self.cfg.get("robot_speed") or 4)

    def robot(self):
        g, cfg = self.g, self.cfg
        max_q = cfg.get("max_queue_size") or 20
        speed = self.robot_speed()
        q_in, q_pallet, q_out = g["q_load_out"], g["q_pallet_out"], g["q_robot_out"]
        processing_ms = jsround(60000 / speed)

        pw = power_kw(speed, 1.0, 10.0)
        energy = pw * (processing_ms / 3600000)
        total = (g["energy_robot_kwh"] or 0) + energy
        g["energy_robot_kwh"] = total

        def attrs(status, extra=None):
            a = {"robot_speed": speed, "machine_status": status}
            if extra:
                a.update(extra)
            a.update({"ready_pallets": len(q_pallet), "ready_packages": len(q_in), "prepared_packages": len(q_out),
                      "power_kw": jsround(pw, 3), "energy_kwh": jsround(energy, 6),
                      "total_energy_robot_kwh": jsround(total, 3),
                      "consumption_note": f"energy for this cycle at speed {speed}"})
            return a

        def idle_event(status):
            self._emit("robot", {"case_id": "---", "activity": "Robot Processing", "machine": "Robot",
                                 "duration_ms": processing_ms, "attributes": attrs(status)})

        if g["lock_robot"]:
            if not g["ts_blocked_robot"]:
                g["ts_blocked_robot"] = now_ms()
            blocked_ms = now_ms() - g["ts_blocked_robot"]
            g["status_robot"] = "blocked"
            idle_event("blocked")
            self.notify.post("/robot", {"machine": "Robot", "robot_speed": speed, "status": "blocked",
                                        "producing_status": "blocked", "duration_ms": blocked_ms,
                                        "q_in": len(q_in), "q_pallet": len(q_pallet), "q_out": len(q_out), "ts": iso()})
            return

        if len(q_out) >= max_q:
            g["lock_robot"] = True
            g["ts_blocked_robot"] = now_ms()
            g["status_robot"] = "blocked"
            idle_event("blocked")
            self.notify.post("/robot", {"machine": "Robot", "robot_speed": speed, "status": "blocked",
                                        "producing_status": "blocked", "duration_ms": 0, "q_out": len(q_out), "ts": iso()})
            return

        if not q_in or not q_pallet:
            if not g["ts_starving_robot"]:
                g["ts_starving_robot"] = now_ms()
            starving_ms = now_ms() - g["ts_starving_robot"]
            if not q_in and not q_pallet:
                reason = "no_packages_no_pallets"
            elif not q_in:
                reason = "no_packages"
            else:
                reason = "no_pallets"
            g["status_robot"] = "starving"
            idle_event("starving")
            self.notify.post("/robot", {"machine": "Robot", "status": "starving", "robot_speed": speed,
                                        "producing_status": "starving", "duration_ms": starving_ms, "reason": reason,
                                        "q_out": len(q_out), "q_in": len(q_in), "q_pallet": len(q_pallet), "ts": iso()})
            return

        g["ts_blocked_robot"] = None
        g["ts_starving_robot"] = None
        pkg = q_in.pop(0)
        pallet = q_pallet.pop(0)
        g["loaded_pallets"] = (g["loaded_pallets"] or 0) + 1

        quality = robot_quality(speed)
        t0 = now_ms()
        ts_start, ts_end = iso(t0), iso(t0 + processing_ms)
        pkg["ts_robot_start"] = ts_start
        pkg["ts_robot_done"] = ts_end
        pkg["robot_quality_pct"] = jsround(quality * 10000) / 100
        pkg["robot_speed"] = speed
        pkg["pallet_id"] = pallet["pallet_id"]
        pkg["robot_power_kw"] = jsround(pw, 3)
        pkg["robot_energy_kwh"] = jsround(energy, 6)
        q_out.append(pkg)
        g["status_robot"] = "producing"

        self._emit("robot", {"case_id": pkg["package_id"], "activity": "Robot Processing", "machine": "Robot",
                             "ts_start": ts_start, "ts_end": ts_end, "duration_ms": processing_ms,
                             "attributes": attrs("producing", {"produced_quality_pct": pkg["robot_quality_pct"],
                                                               "pallet_id": pallet["pallet_id"]})})
        self.notify.post("/robot", {"machine": "Robot", "status": "producing", "robot_speed": speed,
                                    "processing_ms": processing_ms, "produced_quality_pct": pkg["robot_quality_pct"],
                                    "loaded_pallets": g["loaded_pallets"], "q_in": len(q_in),
                                    "q_pallet": len(q_pallet), "q_out": len(q_out), "ts": ts_start})

    # ───────────────────────── 3-5. Inspections ─────────────────────────
    def _inspect(self, name, topic, activity, lock_key, status_key, q_in_key, q_out_key, prev_done_key,
                 start_key, done_key, ok_key, scrap_reason):
        """Camera and Smartwatch: pop from q_in, random quality check, pass to q_out or send to scrap."""
        g, cfg = self.g, self.cfg
        max_q = cfg.get("max_queue_size") or 20
        q_in, q_out = g[q_in_key], g[q_out_key]

        if g[lock_key]:
            g[status_key] = "blocked"
            return
        if len(q_out) >= max_q:
            g[lock_key] = True
            g[status_key] = "blocked"
            return
        if not q_in:
            g[status_key] = "starving"
            return

        pkg = q_in.pop(0)
        g[status_key] = "producing"
        start = (parse_iso(pkg.get(prev_done_key)) or now_ms()) + STATION_DELAY_MS
        ts_start, ts_end = iso(start), iso(start + INSPECTION_MS)
        pkg[start_key] = ts_start
        pkg[done_key] = ts_end
        quality_ok = random.random() < ((pkg.get("robot_quality_pct") or 95) / 100)
        pkg[ok_key] = quality_ok

        self._emit(topic, {"case_id": pkg["package_id"], "activity": activity, "machine": name,
                           "ts_start": ts_start, "ts_end": ts_end, "duration_ms": INSPECTION_MS,
                           "attributes": {"quality_ok": quality_ok}})
        if quality_ok:
            q_out.append(pkg)
        else:
            g["n_scrap"] += 1
            pkg["scrap_reason"] = scrap_reason
            g["loaded_pallets"] = max(0, (g["loaded_pallets"] or 0) - 1)
            self.scrap_area(pkg)

    def camera(self):
        self._inspect("Camera", "camera", "Camera Inspection", "lock_camera", "status_camera",
                      "q_robot_out", "q_camera_out", "ts_robot_done", "ts_camera_start", "ts_camera_done",
                      "camera_quality_ok", "camera_quality_fail")

    def smartwatch(self):
        self._inspect("Smartwatch", "smartwatch", "Smartwatch Inspection", "lock_watch", "status_watch",
                      "q_camera_out", "q_watch_out", "ts_camera_done", "ts_watch_start", "ts_watch_done",
                      "watch_quality_ok", "smartwatch_quality_fail")

    def labeler(self):
        g = self.g
        q_in = g["q_watch_out"]
        if g["lock_label"]:
            g["status_label"] = "blocked"
            return
        if not q_in:
            g["status_label"] = "starving"
            return

        g["status_label"] = "producing"
        pkg = q_in.pop(0)
        start = (parse_iso(pkg.get("ts_watch_done")) or now_ms()) + STATION_DELAY_MS
        ts_start, ts_end = iso(start), iso(start + INSPECTION_MS)
        pkg["ts_label_start"] = ts_start
        pkg["ts_label_done"] = ts_end
        quality_ok = random.random() < ((pkg.get("robot_quality_pct") or 95) / 100)
        pkg["label_quality_ok"] = quality_ok
        g["loaded_pallets"] = max(0, (g["loaded_pallets"] or 0) - 1)  # free pallet slot regardless of outcome

        self._emit("labeler", {"case_id": pkg["package_id"], "activity": "Apply & Verify Label", "machine": "Labeler",
                               "ts_start": ts_start, "ts_end": ts_end, "duration_ms": INSPECTION_MS,
                               "attributes": {"quality_ok": quality_ok, "outcome": "good" if quality_ok else "scrap"}})
        if quality_ok:
            g["n_good"] += 1
            pkg["outcome"] = "good"
            self.good_area(pkg)
        else:
            g["n_scrap"] += 1
            pkg["scrap_reason"] = "label_verify_fail"
            pkg["outcome"] = "scrap"
            self.scrap_area(pkg)

    # ───────────────────────── 6. Good & Scrap Areas ─────────────────────────
    def good_area(self, pkg):
        n_good = self.g["n_good"]
        ts_end = iso((parse_iso(pkg.get("ts_label_done")) or now_ms()) + STATION_DELAY_MS)
        self._emit("pick-area", {"case_id": pkg["package_id"], "activity": "Pick Area", "machine": "GoodArea",
                                 "ts_start": ts_end, "ts_end": ts_end, "duration_ms": 0,
                                 "attributes": {"n_good": n_good, "outcome": "good"}})
        self.notify.post("/good_area", {"machine": "GoodArea", "package_id": pkg["package_id"], "n_good": n_good,
                                        "ts": ts_end, "full_package": pkg})

    def scrap_area(self, pkg):
        n_scrap = self.g["n_scrap"]
        start = pkg.get("ts_label_done") or pkg.get("ts_watch_done") or pkg.get("ts_camera_done")
        ts_end = iso((parse_iso(start) or now_ms()) + STATION_DELAY_MS)
        self._emit("scrap-area", {"case_id": pkg["package_id"], "activity": "Scrap Area", "machine": "ScrapArea",
                                  "ts_start": ts_end, "ts_end": ts_end, "duration_ms": 0,
                                  "attributes": {"n_scrap": n_scrap, "scrap_reason": pkg.get("scrap_reason") or "unknown",
                                                 "outcome": "scrap"}})
        self.notify.post("/scrap_area", {"machine": "ScrapArea", "package_id": pkg["package_id"], "n_scrap": n_scrap,
                                         "scrap_reason": pkg.get("scrap_reason"), "ts": ts_end, "full_package": pkg})

    # ───────────────────────── Auto-Unlock Watchdog ─────────────────────────
    def watchdog(self):
        g = self.g
        threshold = self.cfg.get("max_queue_size")
        events = []
        if g["lock_load"] and len(g["q_load_out"]) < threshold:
            g["lock_load"] = False
            g["ts_blocked_load"] = None
            events.append({"machine": "LoadPackage", "reason": f"q_load_out={len(g['q_load_out'])}"})
        if g["lock_loadpallet"] and len(g["q_pallet_out"]) < threshold:
            g["lock_loadpallet"] = False
            events.append({"machine": "LoadPallets", "reason": f"q_pallet_out={len(g['q_pallet_out'])}"})
        if g["lock_robot"] and len(g["q_robot_out"]) < threshold:
            g["lock_robot"] = False
            g["ts_blocked_robot"] = None
            events.append({"machine": "Robot", "reason": f"q_robot_out={len(g['q_robot_out'])}"})
        return events

    # ───────────────────────── Cycle Speeds (disturbance) ─────────────────────────
    def random_pallet_speed(self):
        speed = random.randint(1, 20)
        self.cfg["pallet_speed"] = speed
        return speed

    # ───────────────────────── REST handlers ─────────────────────────
    def _machines(self):
        g = self.g
        return {
            "LoadPackage": {"status": g["status_load"], "locked": g["lock_load"]},
            "Robot": {"status": g["status_robot"], "locked": g["lock_robot"]},
            "Camera": {"status": g["status_camera"], "locked": g["lock_camera"]},
            "Smartwatch": {"status": g["status_watch"], "locked": g["lock_watch"]},
            "Labeler": {"status": g["status_label"], "locked": g["lock_label"]},
        }

    def status(self):
        g, cfg = self.g, self.cfg
        n_good, n_scrap = g["n_good"], g["n_scrap"]
        total = n_good + n_scrap
        robot_speed, load_speed = self.robot_speed(), self.load_speed()
        return {
            "ts": iso(),
            "summary": {"n_good": n_good, "n_scrap": n_scrap, "total": total,
                        "yield_pct": jsround(n_good / total * 10000) / 100 if total > 0 else 0},
            "rates": {"load_speed": load_speed, "load_interval_ms": jsround(60000 / load_speed),
                      "robot_speed": robot_speed, "robot_interval_ms": jsround(60000 / robot_speed),
                      "camera_interval_ms": 20000, "watch_interval_ms": 20000, "labeler_interval_ms": 20000},
            "machines": self._machines(),
            "queues": {k: len(g[k]) for k in ("q_load_out", "q_robot_out", "q_camera_out", "q_watch_out")},
            "pallets": {"ready": g["ready_pallets"] or 0, "loaded": g["loaded_pallets"] or 0,
                        "max": cfg.get("max_loadable_pallet") or 8},
            "robot_quality_pct": jsround(robot_quality(robot_speed) * 10000) / 100,
            "config": cfg,
        }

    def update_config(self, update):
        cfg = self.cfg
        for f in ("load_speed", "pallet_speed", "robot_speed", "max_queue_size", "ready_packages", "unlock_threshold"):
            if update.get(f) is not None:
                try:
                    v = float(update[f])
                except (TypeError, ValueError):
                    continue
                if not math.isnan(v) and v > 0:
                    cfg[f] = num(v)
        load_speed = cfg.get("load_speed") or 5
        pallet_speed = cfg.get("pallet_speed") or 3
        robot_speed = cfg.get("robot_speed") or 4
        print(f"config: {cfg}", flush=True)
        return {
            "success": True, "config": cfg,
            "effective_intervals": {"load_interval_ms": jsround(60000 / load_speed),
                                    "pallet_interval_ms": jsround(60000 / pallet_speed),
                                    "robot_interval_ms": jsround(60000 / robot_speed)},
            "note": "Speed changes take effect on next self-timer cycle (within current interval)",
            "ts": iso(),
        }

    def set_robot_speed(self, speed, preset=None):
        self.cfg["robot_speed"] = num(speed)
        q_pct = jsround(robot_quality(speed) * 10000) / 100
        int_ms = jsround(60000 / speed)
        print(f"robot_speed={num(speed)} interval={int_ms}ms quality={q_pct}%", flush=True)
        out = {"success": True, "robot_speed": num(speed), "robot_interval_ms": int_ms,
               "duration_ms_in_eventlog": int_ms, "expected_quality_pct": q_pct,
               "note": "Takes effect on next cycle", "ts": iso()}
        if preset:
            out = {"success": True, "preset": preset, **{k: v for k, v in out.items() if k != "success"}}
        return out

    def set_load_speed(self, speed):
        self.cfg["load_speed"] = num(speed)
        int_ms = jsround(60000 / speed)
        print(f"load_speed={num(speed)} interval={int_ms}ms", flush=True)
        return {"success": True, "load_speed": num(speed), "package_load_interval_ms": int_ms,
                "duration_ms_in_eventlog": int_ms, "note": "Takes effect on next cycle", "ts": iso()}

    def set_pallet_speed(self, speed):
        self.cfg["pallet_speed"] = num(speed)
        int_ms = jsround(60000 / speed)
        print(f"pallet_speed={num(speed)} interval={int_ms}ms", flush=True)
        return {"success": True, "pallet_speed": num(speed), "pallet_load_interval_ms": int_ms,
                "duration_ms_in_eventlog": int_ms, "note": "Takes effect on next cycle", "ts": iso()}

    UNLOCK_MAP = {"load": ("lock_load", "status_load"), "robot": ("lock_robot", "status_robot"),
                  "camera": ("lock_camera", "status_camera"), "watch": ("lock_watch", "status_watch"),
                  "label": ("lock_label", "status_label")}

    def unlock(self, machine):
        machine = (machine or "").lower()
        targets = list(self.UNLOCK_MAP) if machine == "all" else [machine]
        unlocked = []
        for m in targets:
            if m not in self.UNLOCK_MAP:
                return None, {"success": False, "error": f"Unknown: {m}. Valid: load|robot|camera|watch|label|all"}
            lock, status = self.UNLOCK_MAP[m]
            self.g[lock] = False
            self.g[status] = "idle"
            unlocked.append(m)
        print(f"manual unlock: {', '.join(unlocked)}", flush=True)
        return unlocked, {"success": True, "unlocked": unlocked, "ts": iso()}

    def refill_pallets(self, amount):
        self.g["ready_pallets"] = (self.g["ready_pallets"] or 0) + amount
        print(f"+{amount} pallets -> ready_pallets: {self.g['ready_pallets']}", flush=True)
        return {"success": True, "added": amount, "ready_pallets": self.g["ready_pallets"], "ts": iso()}

    def refill_packages(self, amount):
        self.cfg["ready_packages"] = (self.cfg.get("ready_packages") or 0) + amount
        print(f"+{amount} packages -> ready_packages: {self.cfg['ready_packages']}", flush=True)
        return {"success": True, "added": amount, "ready_packages": self.cfg["ready_packages"], "ts": iso()}

    def reset(self):
        g = self.g
        for k in ("n_good", "n_scrap", "package_counter", "pallet_counter"):
            g[k] = 0
        g["ready_pallets"] = self.initial_ready_pallets
        g["loaded_pallets"] = 0
        g["energy_load_kwh"] = g["energy_pallet_kwh"] = g["energy_robot_kwh"] = 0
        for q in ("q_load_out", "q_pallet_out", "q_robot_out", "q_camera_out", "q_watch_out"):
            g[q] = []
        for m in ("load", "loadpallet", "robot", "camera", "watch", "label"):
            g["lock_" + m] = False
            g["status_" + m] = "idle"
        g["ts_blocked_load"] = g["ts_blocked_robot"] = g["ts_starving_robot"] = None
        self.cfg["ready_packages"] = self.initial_config.get("ready_packages", 500)
        print("full reset", flush=True)
        return {"success": True, "message": "Full reset.", "ts": iso()}

    # ───────────────────────── GET /line (Status tab) ─────────────────────────
    def line(self):
        g, cfg, ls = self.g, self.cfg, self.line_status
        now = now_ms()

        def event_is_active(ev, pre, post):
            if not ev or not ev.get("case_id") or ev.get("case_id") == "---":
                return False
            start, end = parse_iso(ev.get("ts_start")), parse_iso(ev.get("ts_end"))
            if start is None or end is None:
                return True
            return start - (pre or 0) <= now <= end + (post or 0)

        def norm_package(pkg, i, queue, stage):
            return {
                "caseId": pkg.get("package_id"), "packageId": pkg.get("package_id"), "palletId": pkg.get("pallet_id"),
                "type": "assembled", "queue": queue, "stage": stage, "index": i,
                "tsCreated": pkg.get("ts_created"), "tsLoadDone": pkg.get("ts_load_done"),
                "tsRobotStart": pkg.get("ts_robot_start"), "tsRobotDone": pkg.get("ts_robot_done"),
                "tsCameraStart": pkg.get("ts_camera_start"), "tsCameraDone": pkg.get("ts_camera_done"),
                "tsWatchStart": pkg.get("ts_watch_start"), "tsWatchDone": pkg.get("ts_watch_done"),
                "tsLabelStart": pkg.get("ts_label_start"), "tsLabelDone": pkg.get("ts_label_done"),
                "robotQualityPct": pkg.get("robot_quality_pct"), "cameraQualityOk": pkg.get("camera_quality_ok"),
                "watchQualityOk": pkg.get("watch_quality_ok"), "labelQualityOk": pkg.get("label_quality_ok"),
                "outcome": pkg.get("outcome"), "scrapReason": pkg.get("scrap_reason"), "source": "queue",
            }

        def norm_box(pkg, i):
            return {"caseId": pkg.get("package_id"), "packageId": pkg.get("package_id"), "type": "box",
                    "queue": "q_load_out", "stage": "loader_to_assembler", "index": i,
                    "tsCreated": pkg.get("ts_created"), "tsLoadDone": pkg.get("ts_load_done"),
                    "chargerSpeed": pkg.get("charger_speed"), "machineStatus": pkg.get("machine_status"),
                    "source": "queue"}

        def norm_pallet(p, i):
            return {"caseId": p.get("pallet_id"), "palletId": p.get("pallet_id"), "type": "pallet",
                    "queue": "q_pallet_out", "stage": "loader_to_assembler", "index": i,
                    "tsCreated": p.get("ts_created"), "tsLoadDone": p.get("ts_load_done"),
                    "palletSpeed": p.get("pallet_speed"), "machineStatus": p.get("machine_status"),
                    "source": "queue"}

        def live_station(ev, key, stage):
            if not ev or not ev.get("case_id") or ev.get("case_id") == "---":
                return None
            start, end = parse_iso(ev.get("ts_start")), parse_iso(ev.get("ts_end"))
            if start is not None and end is not None:
                pre = 2000 if key == "robot" else 4500
                post = 3500 if key == "labeler" else 5500
                if now < start - pre or now > end + post:
                    return None
            a = ev.get("attributes") or {}
            return {
                "caseId": ev["case_id"], "packageId": ev["case_id"], "palletId": a.get("pallet_id"),
                "type": "assembled", "queue": "line_status:" + key, "stage": stage, "index": 0,
                "tsCreated": None, "tsLoadDone": None,
                "tsRobotStart": ev.get("ts_start") if key == "robot" else None,
                "tsRobotDone": ev.get("ts_end") if key == "robot" else None,
                "tsCameraStart": ev.get("ts_start") if key == "camera" else None,
                "tsCameraDone": ev.get("ts_end") if key == "camera" else None,
                "tsWatchStart": ev.get("ts_start") if key == "smartwatch" else None,
                "tsWatchDone": ev.get("ts_end") if key == "smartwatch" else None,
                "tsLabelStart": ev.get("ts_start") if key == "labeler" else None,
                "tsLabelDone": ev.get("ts_end") if key == "labeler" else None,
                "robotQualityPct": a.get("produced_quality_pct"),
                "cameraQualityOk": a.get("quality_ok") if key == "camera" else None,
                "watchQualityOk": a.get("quality_ok") if key == "smartwatch" else None,
                "labelQualityOk": a.get("quality_ok") if key == "labeler" else None,
                "outcome": a.get("outcome"), "scrapReason": a.get("scrap_reason"), "source": "line_status",
            }

        def live_loader(ev, kind):
            if not ev or not ev.get("case_id") or ev.get("case_id") == "---":
                return None
            a = ev.get("attributes") or {}
            raw = ev["case_id"]
            display = raw
            if kind == "box" and isinstance(raw, str):
                for pfx in ("PKG-", "PCK-"):
                    if raw.startswith(pfx):
                        display = "BOX-" + raw[len(pfx):]
            return {
                "caseId": display, "packageId": raw if kind == "box" else None,
                "palletId": raw if kind == "pallet" else None, "type": kind,
                "queue": "line_status:load-package" if kind == "box" else "line_status:load-pallets",
                "stage": "loader_processing", "index": 0,
                "tsCreated": ev.get("ts_start"), "tsLoadDone": ev.get("ts_end"),
                "chargerSpeed": a.get("charger_speed") if kind == "box" else None,
                "palletSpeed": a.get("pallet_speed") if kind == "pallet" else None,
                "machineStatus": a.get("machine_status"), "source": "line_status",
            }

        conveyors = {
            "boxFeed": [x for x in (norm_box(p, i) for i, p in enumerate(g["q_load_out"])) if x["caseId"]],
            "palletFeed": [x for x in (norm_pallet(p, i) for i, p in enumerate(g["q_pallet_out"])) if x["caseId"]],
            "assembledOutput": [x for x in (
                [norm_package(p, i, "q_robot_out", "assembler_to_camera") for i, p in enumerate(g["q_robot_out"])]
                + [norm_package(p, i, "q_camera_out", "camera_to_smartwatch") for i, p in enumerate(g["q_camera_out"])]
                + [norm_package(p, i, "q_watch_out", "smartwatch_to_labeler") for i, p in enumerate(g["q_watch_out"])]
            ) if x["caseId"]],
        }

        live_box = live_loader(ls.get("load-package"), "box")
        if live_box and event_is_active(ls.get("load-package"), 0, 750):
            conveyors["boxFeed"] = [x for x in conveyors["boxFeed"] if x.get("packageId") != live_box["packageId"]]
            conveyors["boxFeed"].append(live_box)
        live_pallet = live_loader(ls.get("load-pallets"), "pallet")
        if live_pallet and event_is_active(ls.get("load-pallets"), 0, 750):
            conveyors["palletFeed"] = [x for x in conveyors["palletFeed"] if x.get("palletId") != live_pallet["palletId"]]
            conveyors["palletFeed"].append(live_pallet)

        for item in (live_station(ls.get("robot"), "robot", "robot_processing"),
                     live_station(ls.get("camera"), "camera", "camera_inspection"),
                     live_station(ls.get("smartwatch"), "smartwatch", "smartwatch_inspection"),
                     live_station(ls.get("labeler"), "labeler", "labeler_inspection")):
            if item:
                conveyors["assembledOutput"] = [x for x in conveyors["assembledOutput"] if x["caseId"] != item["caseId"]]
                conveyors["assembledOutput"].insert(0, item)

        out = dict(ls)
        out.update({
            "config": cfg,
            "queues": {k: len(g[k]) for k in ("q_load_out", "q_pallet_out", "q_robot_out", "q_camera_out", "q_watch_out")},
            "conveyors": conveyors,
            "snapshot": {"ts": iso(), "source": "global_queues_plus_live_line_status_plus_live_loaders_box_prefix_prefer_live_loader",
                         "maxQueueSize": cfg.get("max_queue_size")},
        })
        return out
