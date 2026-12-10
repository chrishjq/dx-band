# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from PySide6.QtCore import QSettings

from dxband.analysis.chord_notation import valid_display_mode
from dxband.constants import MUSICIAN_FONT_SIZE_MIN, TrackKind
from dxband.services.application_paths import default_library_root

MetronomeMode = Literal["off", "count_in", "full"]
METRONOME_MODES: tuple[MetronomeMode, ...] = ("off", "count_in", "full")
ChannelMode = Literal["mono", "stereo"]
CHANNEL_MODES: tuple[ChannelMode, ...] = ("mono", "stereo")
# 耳返目标：None=不使用；left/right=与主输出同设备并拆分声道；int=独立设备
CueOutputTarget = int | Literal["left", "right"] | None
CUE_CHANNEL_TARGETS: tuple[Literal["left", "right"], ...] = ("left", "right")


@dataclass(frozen=True, slots=True)
class ApplicationSettings:
    library_root: Path
    audio_output_device: int | None
    audience_screen_fingerprint: str
    singer_screen_fingerprint: str
    audience_offset_ms: int
    singer_offset_ms: int
    musician_screen_fingerprint: str = ""
    musician_offset_ms: int = 0
    # 耳返输出：None=不使用；"left"/"right"=与主输出同设备拆声道；int=独立设备索引
    cue_audio_output_device: CueOutputTarget = None


@dataclass(frozen=True, slots=True)
class OutputWindowSizes:
    audience_width: int = 0
    audience_height: int = 0
    singer_width: int = 0
    singer_height: int = 0
    musician_width: int = 0
    musician_height: int = 0


@dataclass(frozen=True, slots=True)
class SubtitleFontSizes:
    audience: int = 72
    singer: int = 42
    musician: int = 32


@dataclass(frozen=True, slots=True)
class MusicianDisplaySettings:
    chord_mode: str = "degree"
    beat_lights_visible: bool = False


def _default_main_tracks() -> frozenset[TrackKind]:
    return frozenset(TrackKind)


def _default_cue_tracks() -> frozenset[TrackKind]:
    return frozenset({TrackKind.VOCALS})


@dataclass(frozen=True, slots=True)
class MixerSettings:
    master_volume: float = 0.85
    muted_tracks: frozenset[TrackKind] = frozenset()
    # 每轨左右声道增益（dB）；缺省表示 0 dB / 0 dB
    track_gain_db: dict[TrackKind, tuple[float, float]] = field(default_factory=dict)
    channel_mode: ChannelMode = "mono"
    # 拍子机左右声道增益（dB）
    metronome_gain_db: tuple[float, float] = (0.0, 0.0)
    main_tracks: frozenset[TrackKind] = field(default_factory=_default_main_tracks)
    cue_tracks: frozenset[TrackKind] = field(default_factory=_default_cue_tracks)
    metronome_to_main: bool = True
    metronome_to_cue: bool = True
    # 耳返轨道音量（0–1）；主输出音量仍用 master_volume / 播放页主音量
    cue_volume: float = 0.85
    # 耳返拍子机音量（0–1），独立于耳返轨道音量
    cue_metronome_volume: float = 0.85


@dataclass(frozen=True, slots=True)
class BackgroundVideoSettings:
    mode: str = "fixed"
    fixed_resource_id: str = "none"


@dataclass(frozen=True, slots=True)
class SingerDisplaySettings:
    # 拍子灯跟随 music_info_visible，默认一并开启。
    beat_lights_visible: bool = True
    music_info_visible: bool = True


class SettingsService:
    """使用 QSettings 保存应用级配置。"""

    def __init__(self, settings: QSettings | None = None) -> None:
        self.settings = settings if settings is not None else QSettings("DXBand", "DX Band")
        if settings is None and not self.settings.allKeys():
            previous = QSettings("DXStage", "DX Stage")
            for key in previous.allKeys():
                self.settings.setValue(key, previous.value(key))
            if previous.allKeys():
                self.settings.sync()

    def load(self) -> ApplicationSettings:
        raw_device = self.settings.value("audio/output_device", None)
        try:
            output_device = self._to_int(raw_device, 0) if raw_device not in {None, ""} else None
        except (TypeError, ValueError):
            output_device = None
        stored_root = self.settings.value("library/root", None)
        library_root = (
            Path(str(stored_root)).expanduser() if stored_root else default_library_root()
        )
        cue_device = self._load_cue_output_target(
            self.settings.value("audio/cue_output_device", None)
        )
        return ApplicationSettings(
            library_root=library_root,
            audio_output_device=output_device,
            audience_screen_fingerprint=str(
                self.settings.value("screens/audience_fingerprint", "")
            ),
            singer_screen_fingerprint=str(self.settings.value("screens/singer_fingerprint", "")),
            audience_offset_ms=self._to_int(
                self.settings.value("screens/audience_offset_ms", 0), 0
            ),
            singer_offset_ms=self._to_int(
                self.settings.value("screens/singer_offset_ms", 150), 150
            ),
            musician_screen_fingerprint=str(
                self.settings.value("screens/musician_fingerprint", "")
            ),
            musician_offset_ms=self._to_int(
                self.settings.value("screens/musician_offset_ms", 0), 0
            ),
            cue_audio_output_device=cue_device,
        )

    def save(self, value: ApplicationSettings) -> None:
        self.settings.setValue("library/root", str(value.library_root.expanduser()))
        self.settings.setValue("audio/output_device", value.audio_output_device)
        self.settings.setValue("audio/cue_output_device", value.cue_audio_output_device)
        self.settings.setValue("screens/audience_fingerprint", value.audience_screen_fingerprint)
        self.settings.setValue("screens/singer_fingerprint", value.singer_screen_fingerprint)
        self.settings.setValue("screens/musician_fingerprint", value.musician_screen_fingerprint)
        self.settings.setValue("screens/audience_offset_ms", value.audience_offset_ms)
        self.settings.setValue("screens/singer_offset_ms", value.singer_offset_ms)
        self.settings.setValue("screens/musician_offset_ms", value.musician_offset_ms)
        self.settings.sync()

    def load_language(self) -> str:
        language = str(self.settings.value("appearance/language", "zh"))
        return language if language in {"zh", "en"} else "zh"

    def save_language(self, language: str) -> None:
        if language not in {"zh", "en"}:
            raise ValueError("Unsupported interface language")
        self.settings.setValue("appearance/language", language)
        self.settings.sync()

    def load_output_window_sizes(self) -> OutputWindowSizes:
        """读取两个歌词输出窗口上次使用的窗口尺寸。"""
        return OutputWindowSizes(
            audience_width=max(
                0,
                self._to_int(self.settings.value("screens/audience_window_width", 0), 0),
            ),
            audience_height=max(
                0,
                self._to_int(self.settings.value("screens/audience_window_height", 0), 0),
            ),
            singer_width=max(
                0,
                self._to_int(self.settings.value("screens/singer_window_width", 0), 0),
            ),
            singer_height=max(
                0,
                self._to_int(self.settings.value("screens/singer_window_height", 0), 0),
            ),
            musician_width=max(
                0,
                self._to_int(self.settings.value("screens/musician_window_width", 0), 0),
            ),
            musician_height=max(
                0,
                self._to_int(self.settings.value("screens/musician_window_height", 0), 0),
            ),
        )

    def save_output_window_sizes(self, value: OutputWindowSizes) -> None:
        """持久化两个歌词输出窗口的窗口尺寸。"""
        self.settings.setValue("screens/audience_window_width", value.audience_width)
        self.settings.setValue("screens/audience_window_height", value.audience_height)
        self.settings.setValue("screens/singer_window_width", value.singer_width)
        self.settings.setValue("screens/singer_window_height", value.singer_height)
        self.settings.setValue("screens/musician_window_width", value.musician_width)
        self.settings.setValue("screens/musician_window_height", value.musician_height)
        self.settings.sync()

    def load_subtitle_font_sizes(self) -> SubtitleFontSizes:
        """读取观众屏与歌手屏的字幕字号。"""
        return SubtitleFontSizes(
            audience=max(
                36,
                self._to_int(self.settings.value("screens/audience_font_size", 72), 72),
            ),
            singer=max(
                24,
                self._to_int(self.settings.value("screens/singer_font_size", 42), 42),
            ),
            musician=max(
                MUSICIAN_FONT_SIZE_MIN,
                self._to_int(self.settings.value("screens/musician_font_size", 32), 32),
            ),
        )

    def save_subtitle_font_sizes(self, value: SubtitleFontSizes) -> None:
        """持久化观众屏与歌手屏的字幕字号。"""
        self.settings.setValue("screens/audience_font_size", value.audience)
        self.settings.setValue("screens/singer_font_size", value.singer)
        self.settings.setValue("screens/musician_font_size", value.musician)
        self.settings.sync()

    def load_musician_display_settings(self) -> MusicianDisplaySettings:
        mode = str(self.settings.value("screens/musician_chord_mode", "degree"))
        return MusicianDisplaySettings(
            chord_mode=mode if valid_display_mode(mode) else "degree",
        )

    def save_musician_display_settings(self, value: MusicianDisplaySettings) -> None:
        if not valid_display_mode(value.chord_mode):
            raise ValueError("无效的乐手屏和弦模式")
        self.settings.setValue("screens/musician_chord_mode", value.chord_mode)
        self.settings.remove("screens/musician_beat_lights_visible")
        self.settings.sync()

    def load_singer_display_settings(self) -> SingerDisplaySettings:
        """读取歌手屏显示状态；拍子灯跟随歌曲信息开关。"""
        music_info_visible = self._to_bool(
            self.settings.value("screens/singer_music_info_visible", True)
        )
        return SingerDisplaySettings(
            beat_lights_visible=music_info_visible,
            music_info_visible=music_info_visible,
        )

    def save_singer_display_settings(self, value: SingerDisplaySettings) -> None:
        """持久化歌手屏歌曲信息的显示状态；拍子灯不单独存盘。"""
        self.settings.remove("screens/singer_beat_lights_visible")
        self.settings.setValue("screens/singer_music_info_visible", value.music_info_visible)
        self.settings.sync()

    def load_auto_play_next(self) -> bool:
        """读取播放列表的自动续播开关。"""
        return str(self.settings.value("playback/auto_play_next", False)).lower() in {"true", "1"}

    def save_auto_play_next(self, enabled: bool) -> None:
        """保存自动续播开关，与具体歌曲无关。"""
        self.settings.setValue("playback/auto_play_next", enabled)
        self.settings.sync()

    def load_loop_playlist(self) -> bool:
        """读取播放列表循环播放开关。"""
        return str(self.settings.value("playback/loop_playlist", False)).lower() in {"true", "1"}

    def save_loop_playlist(self, enabled: bool) -> None:
        """保存循环播放开关；开启后末曲之后回到列表开头。"""
        self.settings.setValue("playback/loop_playlist", enabled)
        self.settings.sync()

    def load_web_display_enabled(self, display: str) -> bool:
        if display not in {"musician", "singer"}:
            raise ValueError("无效的网页屏幕类型")
        return self._to_bool(self.settings.value(f"web/{display}_enabled", False))

    def save_web_display_enabled(self, display: str, enabled: bool) -> None:
        if display not in {"musician", "singer"}:
            raise ValueError("无效的网页屏幕类型")
        self.settings.setValue(f"web/{display}_enabled", enabled)
        self.settings.sync()

    def load_metronome_mode(self) -> MetronomeMode:
        """读取拍子机模式（关闭 / 引导 / 全曲），兼容旧版引导拍子声设置。"""
        raw = str(self.settings.value("playback/metronome_mode", "") or "").strip()
        if raw == "count_in":
            return "count_in"
        if raw == "full":
            return "full"
        if raw == "off":
            return "off"
        legacy = self._to_bool(self.settings.value("playback/beat_prompt_sound_enabled", False))
        return "count_in" if legacy else "off"

    def save_metronome_mode(self, mode: MetronomeMode) -> None:
        """保存拍子机模式。"""
        if mode not in METRONOME_MODES:
            raise ValueError(f"无效的拍子机模式：{mode}")
        self.settings.setValue("playback/metronome_mode", mode)
        self.settings.setValue("playback/beat_prompt_sound_enabled", mode != "off")
        self.settings.sync()

    def load_beat_prompt_sound_enabled(self) -> bool:
        """兼容旧接口：拍子机非关闭状态即视为开启。"""
        return self.load_metronome_mode() != "off"

    def save_beat_prompt_sound_enabled(self, enabled: bool) -> None:
        """兼容旧接口：按开启/关闭映射到引导或关闭模式。"""
        self.save_metronome_mode("count_in" if enabled else "off")

    def load_mixer_settings(self) -> MixerSettings:
        """读取跨歌曲共用的音轨静音和主音量。"""
        raw_volume = self.settings.value("mix/master_volume", 0.85)
        try:
            volume = max(0.0, min(1.0, float(str(raw_volume))))
        except (TypeError, ValueError):
            volume = 0.85
        muted = frozenset(
            track
            for track in TrackKind
            if self._to_bool(self.settings.value(f"mix/muted/{track.value}", False))
        )
        track_gain_db: dict[TrackKind, tuple[float, float]] = {}
        for track in TrackKind:
            left_db, right_db = self._load_track_channel_gains_db(track)
            if left_db != 0.0 or right_db != 0.0:
                track_gain_db[track] = (left_db, right_db)
        raw_mode = str(self.settings.value("mix/channel_mode", "mono") or "mono").strip()
        channel_mode: ChannelMode = raw_mode if raw_mode in CHANNEL_MODES else "mono"
        metronome_left = self._parse_track_gain_db(
            self.settings.value("mix/metronome_gain_db_l", 0.0)
        )
        metronome_right = self._parse_track_gain_db(
            self.settings.value("mix/metronome_gain_db_r", 0.0)
        )
        if not (
            self.settings.contains("mix/metronome_gain_db_l")
            or self.settings.contains("mix/metronome_gain_db_r")
        ):
            mono_click = self._parse_track_gain_db(
                self.settings.value("mix/metronome_gain_db", 0.0)
            )
            metronome_left = metronome_right = mono_click
        has_bus_routing = self.settings.contains("mix/bus_routing_version")
        if has_bus_routing:
            main_tracks = frozenset(
                track
                for track in TrackKind
                if self._to_bool(self.settings.value(f"mix/main_track/{track.value}", True))
            )
            cue_tracks = frozenset(
                track
                for track in TrackKind
                if self._to_bool(
                    self.settings.value(
                        f"mix/cue_track/{track.value}",
                        track == TrackKind.VOCALS,
                    )
                )
            )
            metronome_to_cue = self._to_bool(self.settings.value("mix/metronome_to_cue", True))
            raw_cue_volume = self.settings.value("mix/cue_volume", 0.85)
            try:
                cue_volume = max(0.0, min(1.0, float(str(raw_cue_volume))))
            except (TypeError, ValueError):
                cue_volume = 0.85
            raw_cue_click = self.settings.value("mix/cue_metronome_volume", 0.85)
            try:
                cue_metronome_volume = max(0.0, min(1.0, float(str(raw_cue_click))))
            except (TypeError, ValueError):
                cue_metronome_volume = 0.85
        else:
            main_tracks = _default_main_tracks()
            cue_tracks = _default_cue_tracks()
            metronome_to_cue = True
            cue_volume = 0.85
            cue_metronome_volume = 0.85
        # 主输出轨与拍子机由播放页控制；设置里主输出始终全开拍子机路由。
        main_tracks = _default_main_tracks()
        metronome_to_main = True
        return MixerSettings(
            master_volume=volume,
            muted_tracks=muted,
            track_gain_db=track_gain_db,
            channel_mode=channel_mode,
            metronome_gain_db=(metronome_left, metronome_right),
            main_tracks=main_tracks,
            cue_tracks=cue_tracks,
            metronome_to_main=metronome_to_main,
            metronome_to_cue=metronome_to_cue,
            cue_volume=cue_volume,
            cue_metronome_volume=cue_metronome_volume,
        )

    def save_mixer_settings(self, value: MixerSettings) -> None:
        """同步全局混音参数到应用配置。"""
        self.settings.setValue("mix/master_volume", value.master_volume)
        mode: ChannelMode = (
            value.channel_mode if value.channel_mode in CHANNEL_MODES else "mono"
        )
        self.settings.setValue("mix/channel_mode", mode)
        left_click, right_click = value.metronome_gain_db
        left_click = max(-96.0, min(3.52, left_click))
        right_click = max(-96.0, min(3.52, right_click))
        self.settings.setValue("mix/metronome_gain_db_l", left_click)
        self.settings.setValue("mix/metronome_gain_db_r", right_click)
        self.settings.setValue("mix/metronome_gain_db", left_click)
        self.settings.setValue("mix/bus_routing_version", 1)
        self.settings.setValue("mix/metronome_to_main", True)
        self.settings.setValue("mix/metronome_to_cue", value.metronome_to_cue)
        self.settings.setValue(
            "mix/cue_volume", max(0.0, min(1.0, float(value.cue_volume)))
        )
        self.settings.setValue(
            "mix/cue_metronome_volume",
            max(0.0, min(1.0, float(value.cue_metronome_volume))),
        )
        for track in TrackKind:
            self.settings.setValue(f"mix/muted/{track.value}", track in value.muted_tracks)
            left_db, right_db = value.track_gain_db.get(track, (0.0, 0.0))
            left_db = max(-96.0, min(3.52, left_db))
            right_db = max(-96.0, min(3.52, right_db))
            self.settings.setValue(f"mix/gain_db_l/{track.value}", left_db)
            self.settings.setValue(f"mix/gain_db_r/{track.value}", right_db)
            # 兼容旧版单滑轨配置键：写入左声道值
            self.settings.setValue(f"mix/gain_db/{track.value}", left_db)
            self.settings.setValue(f"mix/main_track/{track.value}", track in value.main_tracks)
            self.settings.setValue(f"mix/cue_track/{track.value}", track in value.cue_tracks)
        self.settings.sync()

    def _load_track_channel_gains_db(self, track: TrackKind) -> tuple[float, float]:
        """读取左右声道增益；旧版单值配置会同时应用到两声道。"""
        has_left = self.settings.contains(f"mix/gain_db_l/{track.value}")
        has_right = self.settings.contains(f"mix/gain_db_r/{track.value}")
        if has_left or has_right:
            return (
                self._parse_track_gain_db(
                    self.settings.value(f"mix/gain_db_l/{track.value}", 0.0)
                ),
                self._parse_track_gain_db(
                    self.settings.value(f"mix/gain_db_r/{track.value}", 0.0)
                ),
            )
        mono = self._parse_track_gain_db(self.settings.value(f"mix/gain_db/{track.value}", 0.0))
        return (mono, mono)

    @staticmethod
    def _parse_track_gain_db(raw_gain: object) -> float:
        try:
            return max(-96.0, min(3.52, float(str(raw_gain))))
        except (TypeError, ValueError):
            return 0.0

    def load_background_video_settings(self) -> BackgroundVideoSettings:
        mode = str(self.settings.value("background_video/mode", "fixed"))
        if mode not in {"random", "fixed"}:
            mode = "fixed"
        return BackgroundVideoSettings(
            mode=mode,
            fixed_resource_id=str(
                self.settings.value("background_video/fixed_resource_id", "none")
            ),
        )

    def save_background_video_settings(self, value: BackgroundVideoSettings) -> None:
        if value.mode not in {"random", "fixed"}:
            raise ValueError("背景视频播放策略必须为 random 或 fixed")
        self.settings.setValue("background_video/mode", value.mode)
        self.settings.setValue("background_video/fixed_resource_id", value.fixed_resource_id)
        self.settings.sync()

    def load_audience_font_id(self) -> str:
        return str(self.settings.value("appearance/audience_font_id", "default"))

    def save_audience_font_id(self, font_id: str) -> None:
        self.settings.setValue("appearance/audience_font_id", font_id)
        self.settings.sync()

    @staticmethod
    def _load_cue_output_target(raw: object) -> CueOutputTarget:
        if raw in {None, ""}:
            return None
        text = str(raw).strip()
        if text in CUE_CHANNEL_TARGETS:
            return text  # type: ignore[return-value]
        try:
            return int(text)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _to_int(value: object, default: int) -> int:
        try:
            return int(str(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _to_bool(value: object) -> bool:
        return str(value).lower() in {"true", "1"}
