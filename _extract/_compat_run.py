# -*- coding: utf-8 -*-
"""_compat_run.py —— 金山接口兼容执行器（2026-12-01）

背景：金山 `sheet get-range-data` 返回结构变更
  · 坐标字段 originRow/originCol → rowFrom/colFrom
  · 单元格值 understandableType{type,value} 被移除，只剩 cellText
后果：回写脚本读不到网格（每天成功但写 0 格）、取数脚本抓到全空（驾驶舱空白）。

本执行器在运行目标脚本前对源码做**幂等文本修补**，然后用 __main__ 执行，参数透传。
源码已经改好的（无旧写法）会原样执行，不报错。

用法：
  python _extract/_compat_run.py _extract/_sync_form_to_tanks.py --since 8
  python _extract/_compat_run.py _extract/fetch_kdocs.py
"""
import io
import os
import sys

# 每条：(旧片段, 新片段)。都是单行替换，命中即修，不命中就跳过。
PATCHES = [
    # ① 回写脚本：坐标字段改名（保留旧字段兜底）
    (
        'r, col_ = c.get("originRow"), c.get("originCol")',
        'r, col_ = (c.get("rowFrom") if c.get("rowFrom") is not None else c.get("originRow")), '
        '(c.get("colFrom") if c.get("colFrom") is not None else c.get("originCol"))',
    ),
    # ② 销售同步 / 卸载体检：同上（单引号写法）
    (
        "r, col = c.get('originRow'), c.get('originCol')",
        "r, col = (c.get('rowFrom') if c.get('rowFrom') is not None else c.get('originRow')), "
        "(c.get('colFrom') if c.get('colFrom') is not None else c.get('originCol'))",
    ),
    # ③ 取数脚本：接口不再返回 understandableType ⇒ 用 cellText 反推一个，旧逻辑即可原样工作
    (
        'return det.get("rangeData") or []',
        '''_rd = det.get("rangeData") or []
    for _c in _rd:
        if not isinstance(_c.get("understandableType"), dict):
            _t = _c.get("cellText")
            if _t is None or str(_t).strip() == "":
                _c["understandableType"] = {"type": "string", "value": ""}
            else:
                _s = str(_t).strip()
                try:
                    _c["understandableType"] = {"type": "double", "value": float(_s.replace(",", ""))}
                except Exception:
                    _c["understandableType"] = {"type": "string", "value": str(_t)}
    return _rd''',
    ),
]


def main():
    if len(sys.argv) < 2:
        print("用法: python _compat_run.py <目标脚本> [参数...]", file=sys.stderr)
        return 2
    target = sys.argv[1]
    if not os.path.isabs(target):
        target = os.path.abspath(target)
    if not os.path.exists(target):
        print("目标脚本不存在: %s" % target, file=sys.stderr)
        return 2

    src = io.open(target, encoding="utf-8").read()
    applied = 0
    for old, new in PATCHES:
        if old in src:
            src = src.replace(old, new)
            applied += 1
    print("[compat] %s：命中并修补 %d 处%s"
          % (os.path.basename(target), applied, "" if applied else "（源码已是新写法，原样执行）"))

    sys.argv = [target] + sys.argv[2:]
    g = {"__name__": "__main__", "__file__": target, "__builtins__": __builtins__}
    try:
        exec(compile(src, target, "exec"), g)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
