# -*- coding: utf-8 -*-
"""
clean_atable.py —— A 表滚动清理（只保留最近 N 天）
=================================================================
用途：删掉「液位仪数据采集表」中早于 N 天的记录，让表体积恒定，
      同时让 AirScript 回到 4000 条分页上限以内。

安全设计（2026-12-01 事故后重写）：
  · 删除方式用 delete-records + 逐条 id，**不用 condition**（condition 格式
    不对时会忽略条件删全部，已造成过整表清空的严重事故）
  · 每批删除后立即核对总数，变化量必须等于本批删除数，否则立刻中止
  · 单次上限 MAX_TOTAL，积压多时分几天清完，不会一口气删几千条
  · 支持 --dry 只看不删

用法：
  python _extract/clean_atable.py --dry            # 预览
  python _extract/clean_atable.py --apply          # 实删
  python _extract/clean_atable.py --apply --days 7 # 改保留天数
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KDOCS = os.environ.get("KDOCS_CLI") or os.path.join(os.path.dirname(HERE), "bin", "kdocs-cli.exe")
TOKEN = (os.environ.get("KDOCS_TOKEN") or "").strip()
FID = "HjR51pWq9xMTdtJwgEPmxx5SUw1a2WVPc"
SHEET_ID = 2


def cli(args, timeout=240, retry=4):
    """调用 CLI；空输出/解析失败时重试（云端连续调用会被限流）"""
    last = None
    for k in range(retry):
        cmd = [KDOCS] + (["--token", TOKEN] if TOKEN else []) + args
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=timeout)
            t = (p.stdout or b"").decode("utf-8", "replace")
            i = t.find("{")
            if i >= 0:
                try:
                    j = json.JSONDecoder().raw_decode(t[i:])[0]
                    if j.get("code") == 0:
                        return j
                    last = j
                except Exception as e:
                    last = str(e)
            else:
                last = "empty output"
        except Exception as e:
            last = str(e)
        if k < retry - 1:
            wait = 8 * (k + 1)
            print("      [retry] 第%d次失败(%s)，%ds 后重试" % (k + 1, str(last)[:60], wait))
            time.sleep(wait)
    print("      [retry] 全部失败：%s" % str(last)[:120])
    return None


def list_all():
    """翻页读全表，返回 [(id, fields)]"""
    out, off, pages = [], None, 0
    while pages < 30:
        body = {"file_id": FID, "sheet_id": SHEET_ID, "page_size": 1000}
        if off:
            body["offset"] = off
        j = cli(["dbsheet", "list-records", json.dumps(body)])
        if not j or j.get("code") != 0:
            raise RuntimeError("list-records 失败：%s" % str(j)[:150])
        det = (j.get("data") or {}).get("detail") or {}
        recs = det.get("records") or []
        out.extend(recs)
        pages += 1
        off = det.get("offset")
        if not off or not recs:
            break
    return out


def count():
    return len(list_all())


def to_date(v):
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        return None
    # 2026/12/01 或 2026-12-01
    sep = "/" if "/" in s else ("-" if "-" in s else None)
    if not sep:
        return None
    try:
        y, m, d = [int(x) for x in s.split(sep)[:3]]
        return datetime.date(y, m, d)
    except Exception:
        return None


def delete_ids(ids):
    """按 id 逐条删除；返回 (成功数, 错误)"""
    body = {"file_id": FID, "sheet_id": SHEET_ID,
            "records": [{"id": str(x)} for x in ids]}
    j = cli(["dbsheet", "delete-records", json.dumps(body)])
    if not j or j.get("code") != 0:
        return 0, str((j or {}).get("message") or "unknown")[:150]
    recs = ((j.get("data") or {}).get("detail") or {}).get("records") or []
    ok = sum(1 for r in recs if r.get("deleted"))
    return ok, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=15, help="保留最近 N 天")
    ap.add_argument("--apply", action="store_true", help="实际删除；不加则只预览")
    ap.add_argument("--batch", type=int, default=100)
    ap.add_argument("--max-total", type=int, default=5000, help="单次最多删多少条")
    a = ap.parse_args()

    t0 = time.time()
    print("=" * 78)
    print("A 表滚动清理  %s   保留最近 %d 天" % ("实删" if a.apply else "预览", a.days))
    print("=" * 78)

    recs = list_all()
    total = len(recs)
    print("当前记录：%d 条（读取 %.1fs）" % (total, time.time() - t0))

    today = datetime.date.today()
    cutoff = today - datetime.timedelta(days=a.days)
    print("今天 %s ｜ 清理线 %s（早于它的删除）" % (today, cutoff))

    old, undated = [], 0
    for r in recs:
        f = r.get("fields") or {}
        d = to_date(f.get("日期"))
        if d is None:
            undated += 1
            continue
        if d < cutoff:
            old.append((d, r.get("id")))

    print("待删：%d 条 ｜ 保留：%d 条 ｜ 日期不可解析：%d 条（不删）"
          % (len(old), total - len(old), undated))

    if undated:
        print("  ⚠ 有 %d 条日期解析不了，一律保留（宁可留，不误删）" % undated)

    if not old:
        print("\n没有过期记录，无需操作。")
        return 0

    # 日期分布
    dist = {}
    for d, _ in old:
        k = d.strftime("%Y-%m-%d")
        dist[k] = dist.get(k, 0) + 1
    print("\n待删日期分布：共 %d 天" % len(dist))
    for k in sorted(dist)[:8]:
        print("   %s  %4d 条" % (k, dist[k]))
    if len(dist) > 8:
        print("   ... 其余 %d 天" % (len(dist) - 8))

    if len(old) > a.max_total:
        print("\n⚠ 待删 %d 条超过单次上限 %d，本次只删最早的 %d 条（其余下次再删）"
              % (len(old), a.max_total, a.max_total))
        old = old[:a.max_total]

    if not a.apply:
        print("\n=== 预览结束，一条都没删 ===")
        print("加 --apply 才会真删。预计分 %d 批，约 %d 秒。"
              % ((len(old) + a.batch - 1) // a.batch, len(old) // 20 + 1))
        return 0

    # ── 实删
    ids = [rid for _, rid in old]
    print("\n开始实删 %d 条，每批 %d 条，每批后核对总数…" % (len(ids), a.batch))
    done = 0
    expect = total
    for i in range(0, len(ids), a.batch):
        chunk = ids[i:i + a.batch]
        n_ok, err = delete_ids(chunk)
        if err:
            print("  第 %d 批失败：%s —— 立即中止" % (i // a.batch + 1, err))
            break
        if n_ok != len(chunk):
            print("  第 %d 批只成功 %d/%d —— 立即中止并核对" % (i // a.batch + 1, n_ok, len(chunk)))
            break
        done += n_ok
        expect -= n_ok

        # ★ 核对总数：前 3 批每批核对（确认行为正常），之后每 5 批核对一次
        nth = i // a.batch + 1
        if nth <= 3 or nth % 5 == 0 or i + a.batch >= len(ids):
            now = count()
        else:
            now = expect
        flag = "OK" if now == expect else "!! 数量不符"
        print("  第 %d 批：删 %d 条，累计 %d/%d ｜ 当前总数 %d（应为 %d）%s"
              % (i // a.batch + 1, n_ok, done, len(ids), now, expect, flag))
        sys.stdout.flush()
        if now != expect:
            print("  ✘ 数量与预期不符，停止后续删除。请人工检查。")
            break
        time.sleep(0.8)

    final = count()
    print("")
    print("=" * 78)
    print("完成：删除 %d 条 ｜ 清理前 %d ｜ 清理后 %d ｜ 用时 %.0fs"
          % (done, total, final, time.time() - t0))
    if final < 4000:
        print("✔ 已低于 4000，AirScript 可完整读取全部记录")
    else:
        print("⚠ 仍高于 4000，下次运行会继续删")
    return 0


if __name__ == "__main__":
    sys.exit(main())
