"""EdgeTTS 后端 — 基于 edge_tts 的在线神经语音合成。

质量最佳（中文推荐 XiaoxiaoNeural / YunxiNeural），但必须联网。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import List, Optional, Tuple

from loguru import logger

from engines.base import TTSEngine


class EdgeTTSEngine(TTSEngine):
    """使用 edge_tts 将文本合成为 mp3 文件。"""

    name = "edge"
    DEFAULT_VOICE = "zh-CN-XiaoxiaoNeural"
    # 语音列表按网络结果缓存，避免每次刷新都请求，也避免卸载时长时间等待
    _VOICE_CACHE_TTL = 3600.0
    _voice_cache: Optional[List[Tuple[str, str, str]]] = None
    _voice_cache_at: float = 0.0

    def __init__(self, voice: str = "zh-CN-XiaoxiaoNeural") -> None:
        self._voice = voice or self.DEFAULT_VOICE
        logger.debug("[TTS.Edge] 初始化, voice={}", self._voice)
        import edge_tts  # 延迟导入，避免无网络/未安装时拖累其它引擎

        self._edge_tts = edge_tts

    @staticmethod
    def is_available() -> bool:
        try:
            import edge_tts  # noqa: F401

            return True
        except ImportError:
            logger.debug("[TTS.Edge] is_available=False, 未安装 edge_tts")
            return False

    @staticmethod
    def list_voices() -> List[Tuple[str, str, str]]:
        import time

        now = time.monotonic()
        cached = EdgeTTSEngine._voice_cache
        if cached and now - EdgeTTSEngine._voice_cache_at < EdgeTTSEngine._VOICE_CACHE_TTL:
            return list(cached)
        try:
            import edge_tts

            async def _fetch():
                return await asyncio.wait_for(edge_tts.list_voices(), timeout=10)

            voices = asyncio.run(_fetch())
            result = [
                (v["ShortName"], f"{v['ShortName']} ({v.get('Locale', '')})", v.get("Locale", ""))
                for v in voices
            ]
            if result:
                EdgeTTSEngine._voice_cache = result
                EdgeTTSEngine._voice_cache_at = now
            return result
        except Exception as e:
            logger.warning("[TTS.Edge] list_voices 失败: {}", e)
            if cached:
                return list(cached)
            return [("zh-CN-XiaoxiaoNeural", "zh-CN-XiaoxiaoNeural (zh-CN)", "zh-CN")]

    def set_voice(self, voice_id: str) -> None:
        self._voice = voice_id or self.DEFAULT_VOICE
        logger.debug("[TTS.Edge] 语音切换为: {}", self._voice)

    def get_current_voice(self) -> str:
        return self._voice

    def synthesize(self, text: str, out_path: Path) -> None:
        logger.debug("[TTS.Edge] 开始合成, 文本长度={}, 输出={}", len(text), out_path)
        asyncio.run(self._synthesize_async(text, out_path))

    async def _synthesize_async(self, text: str, out_path: Path) -> None:
        # edge-tts 用 ±N% 表示相对语速
        pct = round((self._rate - 1.0) * 100)
        communicate = self._edge_tts.Communicate(
            text=text,
            voice=self._voice,
            rate=f"{pct:+d}%",
            connect_timeout=8,
            receive_timeout=20,
        )
        try:
            await communicate.save(str(out_path))
        except Exception as e:
            status = getattr(e, "status", None)
            response = getattr(e, "response", None)
            if status is None and response is not None:
                status = getattr(response, "status", None)
            if status == 403 or "403" in str(e):
                # 网络策略/代理返回 403，常被误读成「权限不足」；明确文案便于定位
                raise RuntimeError(
                    "在线语音服务拒绝访问（HTTP 403，多为代理/校园网/公司网络策略拦截），"
                    "将自动切换离线引擎"
                ) from e
            raise
        logger.debug(
            "[TTS.Edge] 合成完成: {} ({} bytes)",
            out_path,
            out_path.stat().st_size if out_path.exists() else 0,
        )
