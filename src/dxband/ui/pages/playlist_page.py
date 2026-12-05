# SPDX-FileCopyrightText: 2026 DX Band
# SPDX-License-Identifier: GPL-3.0-only

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QDrag, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QWidget,
)

from dxband.creation.package_validator import SongPackage
from dxband.ui.page_layout import (
    BUTTON_ROW_SPACING,
    add_page_header,
    create_page_layout,
    set_button_icon,
)
from dxband.ui.public_messages import public_message


class ReorderablePlaylistTable(QTableWidget):
    """支持内部拖拽调整行顺序的播放列表表格。"""

    row_reordered = Signal(int, int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._drag_source_row = -1
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def _active_source_row(self) -> int:
        source_row = self.currentRow()
        if source_row < 0:
            selected = self.selectedIndexes()
            if selected:
                source_row = selected[0].row()
        return source_row if 0 <= source_row < self.rowCount() else -1

    def startDrag(self, supportedActions: Qt.DropAction) -> None:
        source_row = self._active_source_row()
        if source_row < 0:
            return
        indexes = self.selectedIndexes()
        if not indexes:
            return
        mime = self.model().mimeData(indexes)
        if mime is None:
            return
        self._drag_source_row = source_row
        try:
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.MoveAction, Qt.DropAction.MoveAction)
        finally:
            self._drag_source_row = -1

    def dropEvent(self, event: QDropEvent) -> None:
        if event.source() is not self or self.rowCount() == 0:
            event.ignore()
            return
        source_row = (
            self._drag_source_row
            if 0 <= self._drag_source_row < self.rowCount()
            else self._active_source_row()
        )
        if source_row < 0:
            event.ignore()
            return
        pos = event.position().toPoint()
        drop_row = self.rowAt(pos.y())
        if drop_row == -1:
            target_row = self.rowCount() - 1
        elif drop_row == source_row:
            target_row = source_row
        else:
            rect = self.visualRect(self.indexAt(pos))
            if pos.y() > rect.center().y():
                target_row = drop_row if source_row < drop_row else drop_row + 1
            else:
                target_row = drop_row - 1 if source_row < drop_row else drop_row
        target_row = max(0, min(self.rowCount() - 1, target_row))
        event.acceptProposedAction()
        if target_row != source_row:
            self.row_reordered.emit(source_row, target_row)


class PlaylistPage(QWidget):
    add_songs_requested = Signal()
    load_requested = Signal(int)
    remove_requested = Signal(int)
    move_requested = Signal(int, int)
    reorder_requested = Signal(int, int)

    def __init__(self, *, embedded: bool = False) -> None:
        super().__init__()
        self.setObjectName("embeddedPlaylistPage" if embedded else "playlistPage")
        self.setProperty("embedded", embedded)
        layout = create_page_layout(self)
        if embedded:
            layout.setContentsMargins(20, 28, 20, 26)
        self.add_songs_button = QPushButton("添加歌曲", self)
        self.add_songs_button.setObjectName("playlistAddSongsButton")
        self.add_songs_button.setProperty("role", "primary")
        set_button_icon(self.add_songs_button, "playlist-add.svg")
        self.add_songs_button.clicked.connect(self.add_songs_requested)
        subtitle = (
            "双击切换曲目，拖动调整顺序"
            if embedded
            else "安排演出顺序；双击切换曲目，拖动调整顺序"
        )
        add_page_header(
            layout,
            self,
            "播放列表",
            subtitle,
            self.add_songs_button,
        )

        self.song_list = ReorderablePlaylistTable(self)
        self.song_list.setObjectName("playlistTable")
        self.song_list.setColumnCount(4)
        self.song_list.setHorizontalHeaderLabels(["顺序", "歌曲名称", "歌手", "时长"])
        self.song_list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.song_list.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.song_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.song_list.setAlternatingRowColors(True)
        self.song_list.verticalHeader().setVisible(False)
        header = self.song_list.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.song_list.cellDoubleClicked.connect(lambda _row, _column: self._request_load())
        self.song_list.row_reordered.connect(self.reorder_requested)
        layout.addWidget(self.song_list, 1)

        actions = QHBoxLayout()
        actions.setSpacing(BUTTON_ROW_SPACING)
        up_button = QPushButton("上移", self)
        set_button_icon(up_button, "arrow-up.svg")
        down_button = QPushButton("下移", self)
        set_button_icon(down_button, "arrow-down.svg")
        remove_button = QPushButton("从列表移除", self)
        set_button_icon(remove_button, "remove.svg")
        remove_button.setProperty("role", "danger")
        up_button.clicked.connect(lambda: self._request_move(-1))
        down_button.clicked.connect(lambda: self._request_move(1))
        remove_button.clicked.connect(self._request_remove)
        actions.addWidget(up_button)
        actions.addWidget(down_button)
        actions.addStretch(1)
        actions.addWidget(remove_button)
        layout.addLayout(actions)
        self.status_label = QLabel("播放列表为空", self)
        self.status_label.setObjectName("statusBar")
        layout.addWidget(self.status_label)

    def set_songs(
        self,
        song_ids: tuple[str, ...],
        songs: dict[str, SongPackage],
        current_index: int | None = None,
    ) -> None:
        selected_row = self.song_list.currentRow()
        self.song_list.setRowCount(len(song_ids))
        for row, song_id in enumerate(song_ids):
            package = songs.get(song_id)
            if package is None:
                values = (str(row + 1), "歌曲不存在（无法播放）", song_id, "—")
            else:
                seconds = round(package.config.duration_ms / 1000)
                minutes, remaining = divmod(seconds, 60)
                values = (
                    str(row + 1),
                    package.config.title,
                    package.config.artist or "—",
                    f"{minutes:02d}:{remaining:02d}",
                )
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, song_id)
                if column in (0, 3):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if row == current_index:
                    item.setBackground(QBrush(QColor("#173a2b")))
                    item.setForeground(QBrush(QColor("#75e6a8")))
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.song_list.setItem(row, column, item)
        if 0 <= selected_row < len(song_ids):
            self.song_list.selectRow(selected_row)
        self.status_label.setText(f"播放列表：{len(song_ids)} 首")

    def show_status(self, message: str) -> None:
        self.status_label.setText(public_message(message, "播放列表操作失败，请重试"))

    def _selected_index(self) -> int | None:
        row = self.song_list.currentRow()
        return row if 0 <= row < self.song_list.rowCount() else None

    def _request_load(self) -> None:
        index = self._selected_index()
        if index is not None:
            self.load_requested.emit(index)

    def _request_remove(self) -> None:
        index = self._selected_index()
        if index is not None:
            self.remove_requested.emit(index)

    def _request_move(self, direction: int) -> None:
        index = self._selected_index()
        if index is not None:
            self.move_requested.emit(index, direction)
