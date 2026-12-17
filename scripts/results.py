# -*- coding: utf-8 -*-
"""
정기변경 '변경 결과' 기록.

정기변경 적용일이 지난 뒤 실제로 어떤 종목이 편입·편출됐는지를 지수별로 보여 주기 위한 모듈입니다.

원천은 두 가지이며 화면에 구분해서 표시합니다.
  [확정] data/official_changes.json  한국거래소 발표 명단 (회차별로 추가)
  [추정] 대표 ETF 보유내역의 변화     매 실행마다 구성종목 집합을 비교해 바뀐 종목을 기록

함께 남기는 것
  * 사전 예상: 발표일 전까지 사이트가 띄웠던 편입·편출 후보 → 적중 여부 비교
  * Cap 지수: 변경일 직전 현재 비중·목표 비중과 변경 후 실제 비중

Files (data/)
  official_changes.json  사람이 관리 (거래소 발표 명단)
  members.json           마지막으로 관측한 구성종목 집합 (자동)
  changes_log.json       ETF 보유내역 변화 이력 (자동)
  predictions.json       회차별 사전 예상·비중 스냅샷 (자동)
  results.json           화면이 읽는 산출물 (자동)
"""
import datetime as dt
import json
import os
import re

import calendar_rules as CAL

PLACEHOLDER = re.compile(r"기타\d+$")


def norm(s):
    s = re.sub(r"\s+", "", str(s or ""))
    s = re.sub(r"\(.*?\)", "", s)
    s = s.replace("㈜", "").replace("(주)", "")
    return s.upper()


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa
        return default


def save(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
        f.write("\n")


def _d(s):
    return dt.date.fromisoformat(s)


def rounds_for(family, around, years=None):
    """해당 지수 계열의 정기변경 일정(규칙 계산) 목록."""
    fam = next((f for f in CAL.FAMILIES if f["key"] == family), None)
    if not fam:
        return []
    years = years or (around.year - 1, around.year, around.year + 1)
    out = []
    for y in years:
        for m in fam["months"]:
            out.append(fam["fn"](y, m))
    return sorted(out, key=lambda e: e["effective"])


class Recorder:
    def __init__(self, data_dir):
        self.dir = data_dir
        self.official = load(os.path.join(data_dir, "official_changes.json"), {})
        self.members = load(os.path.join(data_dir, "members.json"), {})
        self.log = load(os.path.join(data_dir, "changes_log.json"), {})
        self.pred = load(os.path.join(data_dir, "predictions.json"), {})

    # ------------------------------------------------------------------------------------------
    def official_round(self, key, effective):
        for r in self.official.get(key, []) or []:
            if r.get("effective") == effective:
                return r
        return None

    def observe(self, idx, asof, rec):
        """한 번의 수집 결과(rec: latest.json의 지수 항목)를 기록한다."""
        key = idx["key"]
        if rec.get("stale") or not rec.get("holdings"):
            return
        pdf = rec.get("pdf_date") or asof.replace("-", "")
        cur = {}
        for h in rec["holdings"]:
            if PLACEHOLDER.search(h.get("name") or ""):
                return  # 샘플 데이터
            cur[norm(h["name"])] = {"name": h["name"], "code": h.get("code"), "weight": h.get("weight")}
        for n in rec.get("unmatched") or []:
            if n and n != "존재하지않는종목":
                cur.setdefault(norm(n), {"name": n, "code": None, "weight": None})
        # 수집이 일부만 된 경우를 변경으로 오인하지 않도록
        if len(cur) < idx["size"] * 0.85:
            return

        prev = self.members.get(key)
        if prev and prev.get("pdf_date") and pdf < prev["pdf_date"]:
            return
        if prev:
            pm = prev["members"]
            ins = [cur[k] for k in cur if k not in pm]
            outs = [pm[k] for k in pm if k not in cur]
            if (ins or outs) and len(ins) + len(outs) <= max(6, idx["size"] * 0.4):
                self.log.setdefault(key, []).append({
                    "seen": asof, "pdf_before": prev["pdf_date"], "pdf_after": pdf,
                    "in": ins, "out": outs})
        self.members[key] = {"pdf_date": pdf, "asof": asof,
                             "since": (prev or {}).get("since") or asof, "members": cur}

        self._snapshot(idx, asof, pdf, rec)

    def _snapshot(self, idx, asof, pdf, rec):
        key, fam = idx["key"], idx["family"]
        today = _d(asof)
        store = self.pred.setdefault(key, {})
        for ev in rounds_for(fam, today):
            eff = _d(ev["effective"])
            if abs((eff - today).days) > 70:
                continue
            off = self.official_round(key, ev["effective"])
            # 발표 전 예상만 '사전 예상'으로 인정한다. 공식 발표일을 모르면 변경일 17영업일 전
            # (실제 발표는 통상 3주 전: 2026-06 → 15영업일, 2026-12 → 17영업일)에서 동결한다.
            announce = (_d(off["announce"]) if off and off.get("announce")
                        else CAL.add_bdays(eff, -17))
            slot = store.setdefault(ev["effective"], {"review": ev["review"]})
            pre_cut = CAL.prev_bday(eff)            # ETF PDF는 변경일 전 영업일자부터 새 구성을 반영
            if idx.get("cap"):
                if today < eff and pdf < pre_cut.strftime("%Y%m%d") and (eff - today).days <= 10:
                    slot["pre"] = {"asof": asof, "pdf_date": pdf, "rows": [
                        {"name": r["name"], "code": r["code"], "cur": r.get("cur_weight"),
                         "target": r.get("target_weight")} for r in rec.get("rows", [])]}
                elif (pre_cut.strftime("%Y%m%d") <= pdf <= CAL.add_bdays(eff, 5).strftime("%Y%m%d")
                      and "post" not in slot and "pre" in slot):
                    slot["post"] = {"asof": asof, "pdf_date": pdf, "weights": [
                        {"name": h["name"], "code": h.get("code"), "weight": h.get("weight")}
                        for h in rec["holdings"]]}
            else:
                if today < announce:
                    slot["prediction"] = {"asof": asof, "in": [
                        {"name": r["name"], "code": r["code"], "rank": r.get("rank")}
                        for r in rec.get("rows", []) if r.get("side") == "in"], "out": [
                        {"name": r["name"], "code": r["code"], "rank": r.get("rank")}
                        for r in rec.get("rows", []) if r.get("side") == "out"]}

    # ------------------------------------------------------------------------------------------
    def build(self, indices, today, universe_by_name=None):
        """화면용 results.json 구성."""
        ub = universe_by_name or {}
        out = {"generated": today.isoformat(), "indices": {}}
        for idx in indices:
            key, fam = idx["key"], idx["family"]
            cur_members = (self.members.get(key) or {}).get("members", {})
            log = self.log.get(key, [])
            preds = self.pred.get(key, {})
            since = (self.members.get(key) or {}).get("since")
            rounds = []
            sched = [e for e in rounds_for(fam, today) if _d(e["effective"]) <= today]
            effs = {e["effective"]: e for e in sched}
            for r in self.official.get(key, []) or []:
                effs.setdefault(r["effective"], {"review": r["review"], "effective": r["effective"],
                                                 "announce": r.get("announce")})
            for eff_s in sorted(effs, reverse=True):
                ev = effs[eff_s]
                eff = _d(eff_s)
                lo = CAL.add_bdays(eff, -4).strftime("%Y%m%d")
                hi = CAL.add_bdays(eff, 3).strftime("%Y%m%d")
                obs = [c for c in log if lo <= c["pdf_after"] <= hi]
                etf_in = {norm(x["name"]): x for c in obs for x in c["in"]}
                etf_out = {norm(x["name"]): x for c in obs for x in c["out"]}
                for k in list(etf_in):
                    if k in etf_out:  # 들어왔다 나간 경우 상쇄
                        etf_in.pop(k), etf_out.pop(k)
                off = self.official_round(key, eff_s)
                slot = preds.get(eff_s, {})
                pred = slot.get("prediction")
                if not off and not obs and not slot.get("post"):
                    continue
                rd = {"review": ev.get("review"), "effective": eff_s,
                      "announce": (off or {}).get("announce") or ev.get("announce"),
                      "status": "official" if off else "etf",
                      "pending": eff > today,
                      "source": (off or {}).get("source") or "대표 ETF 보유내역 변화 (공식 명단 입력 전)",
                      "links": (off or {}).get("links", []),
                      "etf_observed": bool(obs),
                      "etf_window": [obs[0]["pdf_before"], obs[-1]["pdf_after"]] if obs else None}
                # 변경일 이전부터 ETF를 추적했어야 ETF 반영 여부를 말할 수 있다
                tracked = bool(since) and since < eff_s
                pin = {norm(x["name"]): x for x in (pred or {}).get("in", [])}
                pout = {norm(x["name"]): x for x in (pred or {}).get("out", [])}

                def item(name, side):
                    k = norm(name)
                    e = (etf_in if side == "in" else etf_out).get(k)
                    code = (e or {}).get("code") or (ub.get(k) or {}).get("code")
                    if not code:
                        code = (cur_members.get(k) or {}).get("code")
                    p = (pin if side == "in" else pout).get(k)
                    it = {"name": name, "code": code,
                          "predicted": (p is not None) if pred else None,
                          "pred_rank": (p or {}).get("rank")}
                    if tracked:
                        now = cur_members.get(k)
                        it["etf_now"] = bool(now)
                        it["weight_now"] = (now or {}).get("weight")
                    return it

                if off:
                    rd["in"] = [item(n, "in") for n in off.get("in", [])]
                    rd["out"] = [item(n, "out") for n in off.get("out", [])]
                    oi = {norm(n) for n in off.get("in", [])}
                    oo = {norm(n) for n in off.get("out", [])}
                    rd["etf_only_in"] = [v["name"] for k, v in etf_in.items() if k not in oi]
                    rd["etf_only_out"] = [v["name"] for k, v in etf_out.items() if k not in oo]
                else:
                    rd["in"] = [item(v["name"], "in") for v in etf_in.values()]
                    rd["out"] = [item(v["name"], "out") for v in etf_out.values()]
                if pred:
                    rd["prediction"] = {
                        "asof": pred["asof"], "n_in": len(pred["in"]), "n_out": len(pred["out"]),
                        "hit_in": sum(1 for x in rd["in"] if x.get("predicted")),
                        "hit_out": sum(1 for x in rd["out"] if x.get("predicted")),
                        "missed_in": [x["name"] for x in pred["in"]
                                      if norm(x["name"]) not in {norm(y["name"]) for y in rd["in"]}][:15],
                    }
                if idx.get("cap") and slot.get("pre"):
                    post = {norm(w["name"]): w for w in (slot.get("post") or {}).get("weights", [])}
                    pre = slot["pre"]
                    rows = []
                    for r in pre["rows"]:
                        p = post.get(norm(r["name"]))
                        rows.append({"name": r["name"], "code": r["code"], "pre": r["cur"],
                                     "target": r["target"],
                                     "post": (p or {}).get("weight") if slot.get("post") else None})
                    for k, w in post.items():
                        if k not in {norm(r["name"]) for r in pre["rows"]}:
                            rows.append({"name": w["name"], "code": w["code"], "pre": None,
                                         "target": None, "post": w["weight"]})
                    rd["weights"] = {"pre_pdf": pre["pdf_date"],
                                     "post_pdf": (slot.get("post") or {}).get("pdf_date"),
                                     "rows": rows}
                rounds.append(rd)
            out["indices"][key] = {"name": idx["name"], "family": fam, "rounds": rounds,
                                   "tracking_since": since,
                                   "etf": idx.get("etf_name") or idx.get("etf")}
        return out

    def save_all(self, results):
        save(os.path.join(self.dir, "members.json"), self.members)
        save(os.path.join(self.dir, "changes_log.json"), self.log)
        save(os.path.join(self.dir, "predictions.json"), self.pred)
        save(os.path.join(self.dir, "results.json"), results)
