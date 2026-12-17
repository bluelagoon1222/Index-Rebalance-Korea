#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
'변경 결과' 기록을 git 이력의 data/latest.json 스냅샷으로 한 번에 다시 만든다.

사이트가 매일 커밋해 온 latest.json에는 대표 ETF 보유내역과 편입·편출 후보가 들어 있으므로,
이를 시간순으로 Recorder에 넣으면 과거 정기변경의 ETF 반영 내역과 사전 예상을 복원할 수 있다.

사용: python scripts/backfill_results.py            (저장소 루트에서, 전체 이력 필요)
"""
import datetime as dt
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from indices import INDICES  # noqa: E402
import results as R  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KST = dt.timezone(dt.timedelta(hours=9))


def snapshots(ref):
    revs = subprocess.check_output(["git", "-C", ROOT, "log", "--format=%H", "--reverse", ref,
                                    "--", "data/latest.json"]).decode().split()
    for r in revs:
        try:
            yield json.loads(subprocess.check_output(["git", "-C", ROOT, "show", r + ":data/latest.json"]))
        except Exception:  # noqa
            continue


def main():
    ref = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
    for f in ("members.json", "changes_log.json", "predictions.json"):
        p = os.path.join(DATA, f)
        if os.path.exists(p):
            os.remove(p)
    rec = R.Recorder(DATA)
    last = None
    seen = set()
    for d in snapshots(ref):
        if d.get("sample"):
            continue
        sig = (d.get("generated_at"), d.get("asof"))
        if sig in seen:
            continue
        seen.add(sig)
        for ix in d.get("indices", []):
            cfg = next((i for i in INDICES if i["key"] == ix["key"]), None)
            if cfg:
                rec.observe(cfg, d["asof"], ix)
        last = d
    today = dt.datetime.now(KST).date()
    names = {i["key"]: i.get("etf_name") for i in (last or {}).get("indices", [])}
    idxs = [{**i, "etf_name": names.get(i["key"])} for i in INDICES]
    res = rec.build(idxs, today)
    rec.save_all(res)
    for k, v in res["indices"].items():
        for r in v["rounds"]:
            print(k, r["effective"], r["status"], "in", len(r.get("in", [])), "out", len(r.get("out", [])),
                  "pred", r.get("prediction"), "etf_only", r.get("etf_only_in"), r.get("etf_only_out"))


if __name__ == "__main__":
    main()
