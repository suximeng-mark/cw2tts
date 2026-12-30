"""纯逻辑层自测：不依赖 Qt / 真实 pydantic，验证配置收敛、文案构建与禁播匹配。

运行：python tests/test_logic.py
"""

import os
import sys
import tempfile
import types
from pathlib import Path

# ---- 桩：loguru ------------------------------------------------------------
class _Logger:
    def __getattr__(self, _name):
        return lambda *a, **kw: None


_lg = types.ModuleType("loguru")
_lg.logger = _Logger()
sys.modules["loguru"] = _lg

# ---- 桩：pydantic（环境未安装时用最小实现代替） ----------------------------
try:
    import pydantic  # noqa: F401
except ImportError:
    _pyd = types.ModuleType("pydantic")

    class _FieldInfo:
        def __init__(self, default_factory=None, default=None):
            self.default_factory = default_factory
            self.default = default

    class _BaseModel:
        def __init__(self, **data):
            for name in getattr(type(self), "__annotations__", {}):
                value = getattr(type(self), name, None)
                if isinstance(value, _FieldInfo):
                    value = value.default_factory() if value.default_factory else value.default
                if name in data:
                    value = data[name]
                setattr(self, name, value)

    _pyd.Field = lambda *a, default_factory=None, **k: _FieldInfo(default_factory=default_factory)
    _pyd.BaseModel = _BaseModel
    sys.modules["pydantic"] = _pyd

# ---- 桩：ClassWidgets.SDK --------------------------------------------------
try:
    from ClassWidgets.SDK import ConfigBaseModel  # noqa: F401
except ImportError:
    from pydantic import BaseModel

    _sdk = types.ModuleType("ClassWidgets.SDK")
    _sdk.ConfigBaseModel = BaseModel
    _pkg = types.ModuleType("ClassWidgets")
    _pkg.SDK = _sdk
    sys.modules["ClassWidgets"] = _pkg
    sys.modules["ClassWidgets.SDK"] = _sdk

PLUGIN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_DIR))

from announcer import build_announce_text, find_muted_in_text, find_muted_subject
from tconfig import (
    DEFAULT_TEMPLATES,
    TTSPluginConfig,
    normalize_subject_name,
    normalize_subject_names,
)

_ok = True


def expect(label, cond, extra=""):
    global _ok
    print(f"[{'PASS' if cond else 'FAIL'}] {label}" + (f"  {extra}" if extra else ""))
    if not cond:
        _ok = False


print("=== 1. 默认配置 ===")
c = TTSPluginConfig()
expect("默认启用", c.enabled is True)
expect("默认引擎 auto", c.engine == "auto")
expect("模板齐全", set(DEFAULT_TEMPLATES) <= set(c.templates))
expect("场景默认全开", all(c.announce_types[k] is True for k in DEFAULT_TEMPLATES))
expect("默认音量 1.0", c.volume == 1.0)

print("\n=== 2. 脏配置收敛 ===")
dirty = TTSPluginConfig(
    enabled="off",
    engine="  Piper ",
    voice=None,
    volume=5,
    rate="abc",
    templates={"class": None, "break": 123},
    announce_types={"class": "no", "break": 0, "free": None},
    announce_silent="yes",
    muted_subjects="数学， 语文;\n数学",
    muted_scope="NEXT",
)
expect("enabled 'off' → False", dirty.enabled is False)
expect("engine 归一化", dirty.engine == "piper")
expect("voice None → ''", dirty.voice == "")
expect("volume 限幅到 1.0", dirty.volume == 1.0)
expect("rate 脏值回退 1.0", dirty.rate == 1.0)
expect("模板缺省补齐且非字符串归一", "class" in dirty.templates and "activity" in dirty.templates)
expect("announce_types 收敛",
       dirty.announce_types["class"] is False
       and dirty.announce_types["break"] is False
       and dirty.announce_types["free"] is True)
expect("announce_silent 'yes' → True", dirty.announce_silent is True)
expect("禁播科目去重归一", dirty.muted_subjects == ["数学", "语文"], f"实际 {dirty.muted_subjects}")
expect("muted_scope 大写收敛", dirty.muted_scope == "next")

bad = TTSPluginConfig(enabled=None, volume="bad", muted_scope="xxx", muted_subjects=None)
expect("enabled None 不抛异常", bad.enabled is True)
expect("volume 非数字回退 1.0", bad.volume == 1.0)
expect("muted_scope 未知回退 related", bad.muted_scope == "related")
expect("muted_subjects None → []", bad.muted_subjects == [])

print("\n=== 3. 科目名归一与匹配 ===")
expect("全角空格归一", normalize_subject_name(" 数\u3000学 ") == "数学")
expect("normalize 非字符串列表丢弃", normalize_subject_names([1, None, " 物理 "]) == ["物理"])
expect("子串匹配 数学→数学（理科）",
       find_muted_subject(["数学（理科）"], ["数学"]) == "数学")
expect("不匹配返回 None", find_muted_subject(["语文"], ["数学"]) is None)
expect("文本兜底命中", find_muted_in_text("下节课是 数学（理科）", ["数学"]) == "数学")
expect("空候选跳过", find_muted_subject(["", None], ["数学"]) is None)

print("\n=== 4. 文案构建 ===")
ctx = {
    "subject": "数学", "teacher": "张老师", "location": "101",
    "next_subject": "物理", "next_teacher": "李老师", "next_location": "202",
}
payload = {"provider_id": "com.classwidgets.schedule.runtime.class",
           "title": "上课了", "message": "数学"}
text = build_announce_text(payload, templates=DEFAULT_TEMPLATES, runtime_context=ctx)
expect("上课模板", text == "上课了，数学", f"实际 {text!r}")

bad_tpl = dict(DEFAULT_TEMPLATES, **{"class": "{unknown_key}"})
text = build_announce_text(payload, templates=bad_tpl, runtime_context=ctx)
expect("模板错误回退拼接", text == "上课了。数学", f"实际 {text!r}")

non_sched = {"provider_id": "com.example.other", "title": "提醒", "message": "值日"}
expect("非日程类直接拼接",
       build_announce_text(non_sched) == "提醒。值日")
expect("空内容返回 None", build_announce_text({"provider_id": "x"}) is None)
expect("模板空串回落默认",
       build_announce_text(payload, templates={"class": ""}, runtime_context=ctx) == "上课了，数学")

print("\n=== 5. 音频目录回退 ===")
with tempfile.TemporaryDirectory() as tmp:
    os.environ["LOCALAPPDATA"] = tmp
    import audio_paths

    d = audio_paths.get_audio_dir()
    expect("目录落在 LOCALAPPDATA", str(d).startswith(tmp), f"实际 {d}")
    expect("目录已创建", d.is_dir())
    p = audio_paths.new_audio_path("piper")
    expect("piper 用 .wav", p.suffix == ".wav")
    expect("edge 用 .mp3", audio_paths.new_audio_path("edge").suffix == ".mp3")
    audio_paths.invalidate_audio_dir()
    expect("invalidate 后可重新探测", audio_paths.get_audio_dir() == d)

print("\n全部通过" if _ok else "\n存在失败项")
sys.exit(0 if _ok else 1)
