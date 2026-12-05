# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

"""从歌曲库多选并搜索添加歌曲到播放列表的对话框。"""

from collections.abc import Iterable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from dxband.creation.package_validator import SongPackage
from dxband.ui.page_layout import BUTTON_ROW_SPACING, set_button_icon


class AddToPlaylistDialog(QDialog):
    """支持搜索与多选的歌曲库选歌对话框。"""

    def __init__(
        self,
        songs: Sequence[SongPackage],
        *,
        existing_song_ids: Iterable[str] = (),
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("addToPlaylistDialog")
        self.setWindowTitle("添加歌曲到播放列表")
        self.setModal(True)
        self.resize(680, 520)
        self.setMinimumSize(560, 420)

        self._songs = tuple(songs)
        self._existing_song_ids = frozenset(existing_song_ids)
        self._selected_song_ids: list[str] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("搜索歌曲名、歌手或歌曲包…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._populate_rows)
        root.addWidget(self.search_edit)

        self.empty_label = QLabel("歌曲库暂无可添加的歌曲", self)
        self.empty_label.setObjectName("mutedText")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setVisible(not self._songs)
        root.addWidget(self.empty_label)

        self.song_list = QTableWidget(self)
        self.song_list.setObjectName("addToPlaylistTable")
        self.song_list.setColumnCount(6)
        self.song_list.setHorizontalHeaderLabels(
            ["选择", "歌曲名称", "歌手", "时长", "原KEY", "BPM"]
        )
        self.song_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.song_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.song_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.song_list.setAlternatingRowColors(True)
        self.song_list.verticalHeader().setVisible(False)
        self.song_list.verticalHeader().setDefaultSectionSize(36)
        header = self.song_list.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.song_list.setColumnWidth(0, 52)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for column in (3, 4, 5):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.song_list.itemChanged.connect(self._on_item_changed)
        self.song_list.cellClicked.connect(self._on_cell_clicked)
        root.addWidget(self.song_list, 1)

        actions = QHBoxLayout()
        actions.setSpacing(BUTTON_ROW_SPACING)
        self.selection_label = QLabel("已选 0 首", self)
        self.selection_label.setObjectName("mutedText")
        actions.addWidget(self.selection_label)

        self.select_all_button = QPushButton("全选", self)
        set_button_icon(self.select_all_button, "playlist-add.svg")
        self.select_all_button.clicked.connect(self._select_all_visible)
        self.select_all_button.setEnabled(bool(self._songs))
        actions.addWidget(self.select_all_button)

        self.clear_selection_button = QPushButton("清空选择", self)
        set_button_icon(self.clear_selection_button, "remove.svg")
        self.clear_selection_button.clicked.connect(self._clear_selection)
        self.clear_selection_button.setEnabled(False)
        actions.addWidget(self.clear_selection_button)

        actions.addStretch(1)

        self.cancel_button = QPushButton("取消", self)
        set_button_icon(self.cancel_button, "remove.svg")
        self.cancel_button.clicked.connect(self.reject)
        actions.addWidget(self.cancel_button)

        self.confirm_button = QPushButton("加入播放列表", self)
        set_button_icon(self.confirm_button, "playlist-add.svg")
        self.confirm_button.setProperty("role", "primary")
        self.confirm_button.setDefault(True)
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(self.accept)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        self._populate_rows()

    def selected_song_ids(self) -> tuple[str, ...]:
        return tuple(self._selected_song_ids)

    def _populate_rows(self, query: str = "") -> None:
        normalized_query = query.casefold().strip()
        filtered = [
            package
            for package in self._songs
            if not normalized_query or normalized_query in self._searchable_text(package)
        ]
        selected_set = set(self._selected_song_ids)
        self.song_list.blockSignals(True)
        try:
            self.song_list.setRowCount(len(filtered))
            for row, package in enumerate(filtered):
                song_id = package.config.song_id
                check_item = QTableWidgetItem()
                check_item.setFlags(
                    Qt.ItemFlag.ItemIsUserCheckable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsSelectable
                )
                check_item.setCheckState(
                    Qt.CheckState.Checked if song_id in selected_set else Qt.CheckState.Unchecked
                )
                check_item.setData(Qt.ItemDataRole.UserRole, song_id)
                check_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.song_list.setItem(row, 0, check_item)

                musical = package.config.musical
                duration = self._format_duration(package.config.duration_ms)
                values = (
                    package.config.title,
                    package.config.artist or "—",
                    duration,
                    musical.original_key,
                    str(musical.bpm),
                )
                tooltip = (
                    f"{package.config.title}（已在播放列表中，可再次添加）"
                    if song_id in self._existing_song_ids
                    else package.config.title
                )
                for offset, text in enumerate(values, start=1):
                    item = QTableWidgetItem(text)
                    item.setToolTip(tooltip)
                    if offset >= 3:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    self.song_list.setItem(row, offset, item)
        finally:
            self.song_list.blockSignals(False)
        self.select_all_button.setEnabled(bool(filtered))

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != 0:
            return
        song_id = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(song_id, str) or not song_id:
            return
        checked = item.checkState() == Qt.CheckState.Checked
        if checked:
            if song_id not in self._selected_song_ids:
                self._selected_song_ids.append(song_id)
        else:
            if song_id in self._selected_song_ids:
                self._selected_song_ids.remove(song_id)
        self._sync_selection_ui()

    def _on_cell_clicked(self, row: int, column: int) -> None:
        if column == 0:
            return
        item = self.song_list.item(row, 0)
        if item is None:
            return
        next_state = (
            Qt.CheckState.Unchecked
            if item.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )
        item.setCheckState(next_state)

    def _select_all_visible(self) -> None:
        self.song_list.blockSignals(True)
        try:
            for row in range(self.song_list.rowCount()):
                item = self.song_list.item(row, 0)
                if item is None:
                    continue
                song_id = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(song_id, str) and song_id:
                    item.setCheckState(Qt.CheckState.Checked)
                    if song_id not in self._selected_song_ids:
                        self._selected_song_ids.append(song_id)
        finally:
            self.song_list.blockSignals(False)
        self._sync_selection_ui()

    def _clear_selection(self) -> None:
        self._selected_song_ids.clear()
        self.song_list.blockSignals(True)
        try:
            for row in range(self.song_list.rowCount()):
                item = self.song_list.item(row, 0)
                if item is not None:
                    item.setCheckState(Qt.CheckState.Unchecked)
        finally:
            self.song_list.blockSignals(False)
        self._sync_selection_ui()

    def _sync_selection_ui(self) -> None:
        count = len(self._selected_song_ids)
        self.selection_label.setText(f"已选 {count} 首")
        self.confirm_button.setEnabled(count > 0)
        self.clear_selection_button.setEnabled(count > 0)

    @staticmethod
    def _searchable_text(package: SongPackage) -> str:
        return " ".join(
            (
                package.config.title,
                package.config.artist,
                package.config.song_id,
                package.config.musical.original_key,
            )
        ).casefold()

    @staticmethod
    def _format_duration(duration_ms: int) -> str:
        total_seconds = max(0, round(duration_ms / 1000))
        minutes, seconds = divmod(total_seconds, 60)
        return f"{minutes:02d}:{seconds:02d}"
