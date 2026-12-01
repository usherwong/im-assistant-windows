# -*- coding: utf-8 -*-
"""档案管理窗口（P1：只读）。

一个独立窗口，左边是所有对方档案的列表，右边是选中那条的完整内容：
基本信息、跟进进度、画像（含心理快照）。只读，不能改——改档案还是回面板里改。

数据来源就是 %LOCALAPPDATA%\\jazl\\contacts.json，和面板同一份。
"""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QSplitter, QTableWidget, QTableWidgetItem, QTextBrowser, QVBoxLayout, QWidget,
)
from qfluentwidgets import ComboBox, LineEdit, PushButton

from app import roles, theme

_STAGES = ("全部阶段", "初次接触", "已报价", "等反馈", "已约面试", "已成交", "暂停")
_SORTS = ("最近联系", "名字", "阶段", "风险")


def _risk_level(contact: dict) -> tuple[str, str]:
    """画像里的四类风险取最高一档，返回 (等级, 颜色)。"""
    risk = ((contact.get("portrait") or {}).get("risk") or {})
    order = {"高": 3, "中": 2, "低": 1}
    best = "低"
    for value in risk.values():
        if order.get(str(value), 0) > order.get(best, 0):
            best = str(value)
    color = {"高": theme.P["danger"], "中": theme.P["warning"]}.get(best, theme.P["muted"])
    return best, color


def _name_of(contact: dict) -> str:
    return str(contact.get("display_name") or contact.get("chat_key") or "（未命名）")


def _last_touch(contact: dict) -> str:
    return str(((contact.get("follow_up") or {}).get("last_touch")) or "")


def _stage(contact: dict) -> str:
    return str(((contact.get("follow_up") or {}).get("stage")) or contact.get("stage") or "")


def _detail_html(contact: dict) -> str:
    def row(label, value):
        if not str(value or "").strip():
            return ""
        return (f"<tr><td style='color:{theme.P['muted']};padding:2px 12px 2px 0'>{escape(label)}</td>"
                f"<td style='color:{theme.P['body']}'>{escape(str(value))}</td></tr>")

    name = escape(_name_of(contact))
    parts = [f"<h2 style='margin:0 0 6px 0;color:{theme.P['heading']}'>{name}</h2>"]
    meta = []
    if contact.get("chat_key"):
        meta.append("会话：" + str(contact["chat_key"]))
    if _last_touch(contact):
        meta.append("最近联系：" + _last_touch(contact))
    if meta:
        parts.append(f"<p style='color:{theme.P['muted']};margin:0 0 10px 0'>{escape('　'.join(meta))}</p>")

    parts.append("<table cellspacing='0' cellpadding='0'>")
    for label, key in (("公司", "company"), ("职位", "position"), ("来源", "source"),
                       ("阶段", "stage"), ("用户名", "username"), ("Email", "email"),
                       ("电话", "phone"), ("对方想要什么", "needs")):
        parts.append(row(label, contact.get(key)))
    parts.append("</table>")

    notes = str(contact.get("notes") or "").strip()
    if notes:
        parts.append(f"<h3 style='color:{theme.P['title']};margin:14px 0 4px'>备注</h3>"
                     f"<p style='color:{theme.P['body']};white-space:pre-wrap;margin:0'>{escape(notes)}</p>")

    follow = contact.get("follow_up") or {}
    if any(follow.get(k) for k in ("stage", "next_step", "due")):
        parts.append(f"<h3 style='color:{theme.P['title']};margin:14px 0 4px'>跟进</h3><table cellspacing='0'>")
        parts.append(row("阶段", follow.get("stage")))
        parts.append(row("下一步", follow.get("next_step")))
        parts.append(row("截止", follow.get("due")))
        parts.append("</table>")

    portrait = contact.get("portrait") or {}
    if portrait:
        parts.append(f"<h3 style='color:{theme.P['title']};margin:14px 0 4px'>画像</h3>")
        if portrait.get("summary"):
            parts.append(f"<p style='color:{theme.P['body']};margin:0 0 6px'>{escape(str(portrait['summary']))}</p>")
        parts.append("<table cellspacing='0'>")
        parts.append(row("风格", portrait.get("style")))
        if portrait.get("concerns"):
            parts.append(row("在意", "、".join(map(str, portrait["concerns"]))))
        if portrait.get("motivators"):
            parts.append(row("吃得动", "、".join(map(str, portrait["motivators"]))))
        rel = portrait.get("reliability") or {}
        if rel.get("promised"):
            parts.append(row("兑现", f"承诺 {rel.get('promised', 0)} 次 / 兑现 {rel.get('delivered', 0)} 次"))
        psy = portrait.get("psych") or {}
        if psy:
            bits = [psy.get("state"), ("语气" + psy["distance"]) if psy.get("distance") else "",
                    ("情绪" + psy["valence"]) if psy.get("valence") else ""]
            parts.append(row("心理", " ｜ ".join([b for b in bits if b])))
        if portrait.get("updated_at"):
            parts.append(row("更新于", portrait["updated_at"]))
        parts.append("</table>")
    return "".join(parts)


class ArchiveWindow(QWidget):
    """只读的档案总览。数据每次都从 contacts.json 重新读，改了别的地方再打开就是新的。"""

    def __init__(self, on_open_chat=None):
        super().__init__()
        self.on_open_chat = on_open_chat
        self._rows: list[dict] = []
        self.setWindowTitle("档案管理")
        try:
            from app.overlay import _icon_path
            from PySide6.QtGui import QIcon
            import os as _os
            if _os.path.exists(_icon_path()):
                self.setWindowIcon(QIcon(_icon_path()))
        except Exception:
            pass
        # 主面板是常驻置顶的，档案窗口也得置顶，否则会被它压住
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.resize(1000, 660)
        self.setStyleSheet(
            f"QWidget {{ background: {theme.P['bg']}; color: {theme.P['body']}; }}"
            f"QLineEdit, QComboBox {{ background: {theme.P['card']}; color: {theme.P['body']};"
            f" border: 1px solid {theme.P['border']}; border-radius: 6px; padding: 4px 8px; }}"
            f"QTableWidget {{ background: {theme.P['card']}; color: {theme.P['body']};"
            f" border: 1px solid {theme.P['border']}; gridline-color: {theme.P['border']}; }}"
            f"QHeaderView::section {{ background: {theme.P['bg']}; color: {theme.P['muted']};"
            f" border: none; padding: 6px; }}"
            f"QTableWidget::item:selected {{ background: {theme.P['accent']}; color: {theme.P['on_accent']}; }}"
            f"QTextBrowser {{ background: {theme.P['card']}; border: 1px solid {theme.P['border']};"
            f" border-radius: 8px; padding: 12px; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)

        bar = QHBoxLayout()
        self.search = LineEdit()
        self.search.setPlaceholderText("搜索：姓名 / 公司 / 职位 / 会话名 / 备注")
        self.search.textChanged.connect(self.refresh)
        bar.addWidget(self.search, 2)
        self.stageBox = ComboBox()
        self.stageBox.addItems(list(_STAGES))
        self.stageBox.setMinimumWidth(120)
        self.stageBox.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.stageBox, 1)
        self.sortBox = ComboBox()
        self.sortBox.addItems(list(_SORTS))
        self.sortBox.setMinimumWidth(110)
        self.sortBox.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.sortBox, 1)
        self.countLabel = QLabel("")
        self.countLabel.setStyleSheet(f"color: {theme.P['muted']};")
        bar.addWidget(self.countLabel)
        outer.addLayout(bar)

        split = QSplitter(Qt.Horizontal)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["姓名", "公司 / 职位", "阶段", "最近联系", "风险"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.itemSelectionChanged.connect(self._show_selected)
        self.table.itemDoubleClicked.connect(self._open_chat)
        split.addWidget(self.table)

        right = QWidget()
        right_box = QVBoxLayout(right)
        right_box.setContentsMargins(0, 0, 0, 0)
        self.detail = QTextBrowser()
        self.detail.setOpenExternalLinks(False)
        right_box.addWidget(self.detail, 1)
        self.openButton = PushButton("打开该会话")
        self.openButton.clicked.connect(lambda: self._open_chat())
        self.openButton.setEnabled(False)
        right_box.addWidget(self.openButton)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 4)
        outer.addWidget(split, 1)

        self.hint = QLabel("只读视图。改档案请回面板「角色与档案」；双击一行可以切到那个会话。")
        self.hint.setStyleSheet(f"color: {theme.P['muted']}; font-size: 12px;")
        outer.addWidget(self.hint)

    # ── 数据 ────────────────────────────────────────────────────────────
    def refresh(self):
        contacts = list(roles.load_contacts().get("contacts", {}).values())
        keyword = self.search.text().strip().lower()
        stage = self.stageBox.currentText()
        rows = []
        for contact in contacts:
            if stage in _STAGES[1:] and _stage(contact) != stage:
                continue
            haystack = " ".join(str(contact.get(k) or "") for k in
                                ("display_name", "chat_key", "company", "position", "notes", "needs")).lower()
            if keyword and keyword not in haystack:
                continue
            rows.append(contact)
        sort = self.sortBox.currentText()
        if sort == "最近联系":
            rows.sort(key=lambda c: _last_touch(c), reverse=True)
        elif sort == "名字":
            rows.sort(key=lambda c: _name_of(c))
        elif sort == "阶段":
            rows.sort(key=lambda c: _stage(c))
        elif sort == "风险":
            rows.sort(key=lambda c: {"高": 0, "中": 1, "低": 2}.get(_risk_level(c)[0], 3))

        self._rows = rows
        self.table.setRowCount(len(rows))
        for index, contact in enumerate(rows):
            level, color = _risk_level(contact)
            cells = [
                _name_of(contact),
                " · ".join(str(contact.get(k)) for k in ("company", "position") if contact.get(k)),
                _stage(contact),
                _last_touch(contact),
                level,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 4:
                    item.setForeground(Qt.GlobalColor.red if level == "高" else
                                       (Qt.GlobalColor.yellow if level == "中" else Qt.GlobalColor.gray))
                self.table.setItem(index, column, item)
        self.countLabel.setText(f"共 {len(rows)} 条")
        if rows:
            self.table.selectRow(0)
        else:
            self.detail.setHtml(f"<p style='color:{theme.P['muted']}'>还没有档案。先在面板里和某人聊几句，"
                                f"或手动保存一次对方档案。</p>")
            self.openButton.setEnabled(False)

    def _current(self) -> dict | None:
        row = self.table.currentRow()
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def _show_selected(self):
        contact = self._current()
        if not contact:
            return
        self.detail.setHtml(_detail_html(contact))
        self.openButton.setEnabled(bool(contact.get("chat_key")))

    def _open_chat(self, *_):
        contact = self._current()
        if contact and contact.get("chat_key") and self.on_open_chat:
            self.on_open_chat(contact["chat_key"])

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
