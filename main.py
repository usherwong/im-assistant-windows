# -*- coding: utf-8 -*-
"""父进程：只管界面。截图 + OCR 在 app/worker.py 的子进程里跑，队列里收新消息 →
冒出新的对方消息才调 engine → 悬浮窗给 3 条候选 → 人点「填入」。发送永远手动。静默期零调用。
上下文、结果、聊天记录都按会话名（子进程 OCR 头部标题得来）分开存，切会话不串味。

    pip install rapidocr-onnxruntime numpy windows-capture PySide6-Fluent-Widgets
两个模型（判断 Jev / 起草语言模型）的来源和 key 在独立设置页填写，不用改代码。IDE 里直接 Run。
"""
import ctypes

# 模块级就拿好 user32：_autochat_tick 这类函数在 __main__ 之外也会用到
u32 = ctypes.windll.user32
import multiprocessing
import queue
import threading
import time
import traceback
from collections import deque
from datetime import datetime

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox
from app import archive, autochat as autochat_mod, contacts, metrics, net, psych, roles, settings, update, worker
from app.capture import dpi_aware, find_chat_hwnd, integrity_rid, window_rect
from app.fill import fill, press_enter
from app.overlay import Overlay
from app.version import VERSION
from core.engine import analyze
from core import scenes
from core.summary import summarize, to_text
from core.judgement import assess
from core import netutil
from core.portrait import to_text as portrait_text, update_portrait
from core import psych_deep
import os
from app.i18n import T

# {会话名: {history, result, rev, target, senders}}：每个会话各自的上下文、上次结果和版本号，互不串味
# history 里是 [(who, text, name)]，engine 只认 her/me，name 是群里的发言人（单聊/自己说的是 None）；
# 只是缓冲区，实际喂模型几条由设置里的「参考上下文」决定
# senders：这个群里发过言的人，去重、最近的排最前；target：用户挑的回复对象（None = 跟着最近那个走）
chats = {}
# app / app_obj：当前聊天软件的 key 和 ChatApp（子进程按 key 走，填入框的落点按对象走）
state = {"area": None, "busy": False, "rerun": None, "hwnd": None, "chat": "", "app": None, "app_obj": None}
results = queue.Queue()
update_result = queue.Queue()  # 独立小队列，别跟 results 的 (kind, r, title, revision) 形状搅在一起


def chat_of(title):
    return chats.setdefault(title, {"history": deque(maxlen=60), "result": None, "rev": 0,
                                    "target": None, "senders": []})


def target_of(title):
    """这个会话现在的回复对象：用户挑过且人还在就用它，否则用最近说话的那个；单聊没有发言人 → None。"""
    chat = chat_of(title)
    if chat["target"] in chat["senders"]:
        return chat["target"]
    return chat["senders"][0] if chat["senders"] else None


def fill_reply(text):
    if state["hwnd"] is None:  # 子进程重开过，hwnd 可能换了，用最新的
        raise RuntimeError(T("未找到聊天窗口，请确认已经打开"))
    if state["area"] is None:
        raise RuntimeError(T("输入区域尚不可用，请确认聊天窗口可见（不要最小化）"))
    if settings.reply_target() and ov.at_prefix_enabled():
        target = target_of(ov.current_chat())  # 填进去的是界面上正看着的那个会话的对象
        if target:
            text = f"@{target} " + text  # 纯文本，微信不认成真正的 @，只是让群里看得出在跟谁说
    try:
        fill(state["hwnd"], state["area"], text, state.get("app_obj"))
    except RuntimeError:
        # 剪贴板被占、焦点还没落稳这类都是瞬时问题：等半秒重试一次，还不行才把原因抛给界面
        time.sleep(0.5)
        fill(state["hwnd"], state["area"], text, state.get("app_obj"))


def spawn_worker():
    """开一个采集子进程，它跟着 capture_on 走：置位=采集，清掉=暂停。"""
    p = multiprocessing.Process(target=worker.run,
                                args=(q, state["hwnd"], capture_on, debug_on, state.get("app")),
                                daemon=True)
    p.start()
    return p


def set_debug(on):
    """调试视图开关：开 → 开窗 + 置位（子进程这才开始送帧，一帧 2~3MB）；关 → 清掉 + 收窗。"""
    global dbg
    if not on:
        debug_on.clear()
        if dbg is not None:
            dbg.hide()
        return
    if dbg is None:
        from app.debugwin import DebugWindow

        dbg = DebugWindow(on_close=on_debug_closed)
    dbg.show()
    debug_on.set()


def on_debug_closed():
    """用户直接关了调试窗 = 把开关也关了，否则设置页显示开着但没窗。"""
    debug_on.clear()
    ov.set_debug_switch(False)
    settings.save(debug_view_on=False)


def on_language_changed():
    """主界面切换语言后，同步刷新已经打开过的调试窗。"""
    if dbg is not None:
        dbg.retranslate()


def on_toggle_capture(on):
    """标题栏开关。启动时没找到微信就没有子进程，这会儿再找一次，找到了才真开得起来。"""
    global child
    if not on:
        capture_on.clear()
        return
    if child is None:
        try:
            state["hwnd"], found = find_chat_hwnd()
            state["app"], state["app_obj"] = found.key, found
        except RuntimeError:
            ov.set_capture(False, "未找到聊天窗口，打开后再开启采集")
            return
        child = spawn_worker()
    capture_on.set()


def analyze_bg(msgs, title, revision, reply_to=None):
    """后台线程只跑网络调用，结果丢队列；UI 只在主线程的 tick 里动（Qt 不能跨线程碰）。"""
    try:
        role = roles.role_for(title)          # 这个会话绑的角色（没有就默认角色）
        contact = roles.contact(title)        # 这个会话的对方档案（可能只有 chat_key）
        # 只把「对方刚问到的」事实注入起草：命中才算，命中不了就只发人设卡
        said = next((str(t) for who, t, *_ in reversed(msgs) if who == "her"), "")
        facts = roles.match_facts(role, said) if said else []
        # 本地模型模式：起草走本机 Ollama，判断仍然走 Jev
        if settings.local_model():
            draft_provider = "ollama"
            draft_model = settings.local_model_name() or None
            draft_base = settings.local_base().rstrip("/") + "/v1"
        else:
            draft_provider = settings.draft_provider()
            draft_model = settings.draft_model() or None
            draft_base = settings.draft_base_url() or None
        result = analyze(msgs, settings.relationship(), context=settings.context(),
                         model=draft_model,
                         provider=draft_provider,
                         base_url=draft_base,
                         reply_to=reply_to, style=settings.style(),
                         thinking=settings.thinking(),
                         jev_provider=settings.jev_provider(),
                         jev_model=settings.jev_model() or None,
                         role=role, contact=contact or None, facts=facts)
        result["role"] = role.get("name", "")
        # 研判：本地指标（频率/字数/问句比）+ 判断答案 → 结论和风险（规则合成，不让模型发挥）
        times = chat_of(title).get("times") or []
        local = metrics.summarize(msgs, times[-len(msgs):] if len(times) >= len(msgs) else times)
        result["metrics"] = local
        result["judgement"] = assess(result.get("answers") or {}, local, scenes.for_role(role))
        # 心理博弈：纯本地词表 + 指标，不发请求、不花钱
        try:
            result["psych"] = psych.analyze(msgs, times)
        except Exception:
            result["psych"] = {}
        results.put(("ok", result, title, revision))
    except Exception as e:
        results.put(("err", f"{T('分析失败: ')}{e}{netutil.explain(e)}", title, revision))


def check_update_bg():
    """启动时后台查一次新版本，跟 analyze_bg 一个套路：网络调用在线程里，UI 只在 tick() 里动。"""
    r = update.check_latest(VERSION)
    if r:
        update_result.put(r)


def start_analyze(title, msgs):
    if not settings.has_jev_key():
        ov.set_status("请先在设置中配置模型", "warning")
        return
    if not settings.has_llm_key():
        ov.set_status(lambda name=settings.draft_provider_name():
                      f"{T('起草来源 ')}{name}{T(' 没填密钥，去设置里补上')}", "warning")
        return
    state["busy"] = True
    ov.set_busy(True)
    # 立刻给个反馈：截图 OCR（~1.6s）+ 判断/起草（几秒）这段时间里，状态栏不能还挂着上一条「你已回复」
    ov.set_status("收到新消息，正在生成建议…", "busy")
    reply_to = target_of(title) if settings.reply_target() else None  # 开关关着就是今天的行为
    threading.Thread(target=analyze_bg, args=(msgs, title, chat_of(title)["rev"], reply_to),
                     daemon=True).start()


def on_target_change(title, name):
    """用户挑了回复对象：记下来，这个会话里有对方的话就照新对象重跑一次。"""
    chat = chat_of(title)
    chat["target"] = name
    msgs = list(chat["history"])
    if not any(m[0] == "her" for m in msgs):
        return
    if state["busy"]:
        state["rerun"] = (title, msgs)
        ov.set_busy(True)
    else:
        start_analyze(title, msgs)


def drain():
    """把子进程队列里攒的东西全收掉。"""
    global child
    while True:
        try:
            msg = q.get_nowait()
        except queue.Empty:
            return
        kind = msg[0]
        if kind == "area":  # 只是窗口挪了位置，坐标跟着更新，别的什么都不用动
            state["area"] = msg[1]
            continue
        if kind == "chat":  # 微信切了会话，界面跟过去（用户正浏览别的会话时也跟，微信是准的）
            state["chat"] = msg[1]
            ov.set_chat(msg[1])
            continue
        if kind == "debug":  # 调试视图的一帧；窗口不在就直接丢掉
            if dbg is not None:
                dbg.show_packet(msg[1])
            continue
        if kind == "status":  # 单帧识别失败/报错，提示一下就好，别把正在跑的分析和已知坐标清掉
            ov.set_status(msg[1], "warning")
            ov.log(msg[1])
            continue
        if kind == "paused":  # 子进程确认已暂停
            ov.set_capture(False)
            continue
        if kind == "resumed":  # 子进程重新开始采集
            ov.set_capture(True)
            continue
        if kind == "dead":  # 采集彻底停了（微信关了之类），这才是真的要清状态
            state["area"] = None
            for c in chats.values():  # 在跑的分析作废，回来的结果不再往界面上贴
                c["rev"] += 1
            state["rerun"] = None
            ov.invalidate_replies()
            ov.set_busy(False)
            ov.set_capture(False, msg[1])
            ov.log(msg[1])
            if child is not None:  # 子进程已经不干活了，收掉引用，下次打开开关重开一个
                child.terminate()
                child.join()
                child = None
            continue
        _, title, new, area = msg
        state["area"] = area
        chat = chat_of(title)
        chat["rev"] += 1  # 这个会话有新消息了，它在跑的分析作废
        if title == ov.current_chat():  # 看的是别的会话就别把人家的候选划掉
            ov.invalidate_replies()
        ov.mark_summary_stale(title)  # 总结还在，但已经落后于对话了
        for who, name, text in new:
            chat["history"].append((who, text, name))
            chat.setdefault("times", []).append(datetime.now())
            ov.log_message(who, text, name, chat=title)
            if who == "her" and name:  # 群里发过言的人，去重后最近的排最前
                if name in chat["senders"]:
                    chat["senders"].remove(name)
                chat["senders"].insert(0, name)
        try:
            her_text = "\n".join(str(text) for who, _, text in new if who == "her")
            if her_text.strip():
                notes = contacts.merge(title, her_text, roles)
                contacts.touch(title, roles)
                if notes:
                    ov.log("[档案] 自动写入：" + "；".join(notes))
                    ov.refresh_profile_if_open()
                    ov.set_archive_count(_archive_count())
        except Exception:
            pass
        ov.set_targets(title, chat["senders"], target_of(title))  # 显不显示这一行由悬浮窗按开关决定
        if new[-1][0] == "her":  # 只有对方最新说话才值得分析
            msgs = list(chat["history"])
            if state["busy"]:
                state["rerun"] = (title, msgs)
                ov.set_busy(True)
            else:
                start_analyze(title, msgs)
        else:
            state["rerun"] = None
            ov.set_busy(False)
            ov.set_status("你已回复，等待对方的新消息")


def dock():
    """面板贴着聊天窗口：窗口挪了/改了大小才重新贴一次，没变就什么都不做（每轮 tick 都会问）。
    认不出窗口就保持原位，不硬摆。"""
    global docked
    hwnd = state["hwnd"]
    if hwnd is None:
        return
    try:
        rect = window_rect(hwnd)
    except Exception:
        return
    if rect != docked:
        docked = rect
        ov.dock_to(rect)


summaries = {}          # {会话名: {"text": 五段文本, "rev": 生成时的版本}}
summary_busy = set()    # 正在总结的会话（防止连点）
summary_results = queue.Queue()
portrait_results = queue.Queue()
portrait_busy = set()
psych_results = queue.Queue()
psych_busy = set()
autochat = autochat_mod.AutoChat()


def start_summary(title):
    """点「总结」：后台跑一次，结果回队列；同一条会话不并发跑两次。"""
    if not title or title in summary_busy:
        return
    if not settings.has_llm_key():
        ov.set_status(lambda name=settings.draft_provider_name():
                      f"{T('起草来源 ')}{name}{T(' 没填密钥，去设置里补上')}", "warning")
        return
    msgs = chat_of(title)["history"]
    if not msgs:
        ov.set_summary_error(title, "这个会话还没识别到消息")
        return
    summary_busy.add(title)
    ov.set_summary_busy(title, True)
    threading.Thread(target=summary_bg, args=(title, msgs, chat_of(title)["rev"]), daemon=True).start()


def summary_bg(title, msgs, revision):
    try:
        role = roles.role_for(title)
        contact = roles.contact(title)
        data = summarize(msgs, role=role, contact=contact or None, scene=scenes.for_role(role),
                         provider=settings.draft_provider(),
                         model=settings.draft_model() or None,
                         base_url=settings.draft_base_url() or None)
        summary_results.put(("ok", title, data, revision))
    except Exception as e:
        summary_results.put(("err", title, str(e), revision))



def start_portrait(title):
    """生成/更新画像：后台跑一次，结果回队列（存进 contacts.json）。"""
    if not title or title in portrait_busy:
        return
    if not settings.has_llm_key():
        ov.set_status(lambda name=settings.draft_provider_name():
                      f"{T('起草来源 ')}{name}{T(' 没填密钥，去设置里补上')}", "warning")
        return
    chat = chat_of(title)
    if not chat["history"]:
        return
    portrait_busy.add(title)
    if title == ov.current_chat():
        ov.set_portrait_busy(title, True)
    threading.Thread(target=portrait_bg,
                     args=(title, list(chat["history"]), dict(chat.get("result") or {})),
                     daemon=True).start()


def portrait_bg(title, msgs, result):
    try:
        role = roles.role_for(title)
        contact = roles.contact(title) or None
        times = chat_of(title).get("times") or []
        local = metrics.summarize(msgs, times[-len(msgs):] if len(times) >= len(msgs) else times)
        portrait = update_portrait(
            msgs, role=role, contact=contact, answers=result.get("answers"),
            metrics=local, previous=(contact or {}).get("portrait"),
            psych=psych.to_portrait(result.get("psych") or {}),
            provider=settings.draft_provider(), model=settings.draft_model() or None,
            base_url=settings.draft_base_url() or None)
        roles.upsert_contact(title, portrait=portrait)
        portrait_results.put(("ok", title, portrait))
    except Exception as e:
        portrait_results.put(("err", title, str(e)[:120]))


def _maybe_auto_portrait():
    """晚上聊完自动更新画像：当天有消息 + 最后一条静默 >=30 分钟 + 已过 20:00 + 今天还没更新过。"""
    if not settings.has_llm_key():
        return
    now = datetime.now()
    if now.hour < 20:
        return
    title = ov.current_chat()
    if not title:
        return
    chat = chat_of(title)
    times = chat.get("times") or []
    if not times or times[-1].date() != now.date():
        return
    if (now - times[-1]).total_seconds() < 30 * 60:
        return
    portrait = (roles.contact(title) or {}).get("portrait") or {}
    if portrait.get("updated_at") == now.strftime("%Y-%m-%d"):
        return
    if state.get("auto_portrait") == title:
        return
    state["auto_portrait"] = title
    start_portrait(title)


def start_psych_deep(title):
    """深度解读：把这一轮的心理证据喂给模型，后台跑。"""
    if not title or title in psych_busy:
        return
    result = chat_of(title).get("result") or {}
    psych = result.get("psych") or {}
    if not psych:
        ov.set_status(T("还没有心理证据，等一条新消息再解读"), "warning")
        return
    if settings.local_model():
        provider = "ollama"
        model = settings.local_model_name() or None
        base = settings.local_base().rstrip("/") + "/v1"
    else:
        provider = settings.draft_provider()
        model = settings.draft_model() or None
        base = settings.draft_base_url() or None
    psych_busy.add(title)
    ov.set_psych_deep_busy(title, True)

    def run():
        try:
            data = psych_deep.deep(psych, provider=provider, model=model, base_url=base)
            psych_results.put(("ok", title, psych_deep.to_text(data)))
        except Exception as exc:
            psych_results.put(("err", title, f"{exc}{netutil.explain(exc)}"))

    threading.Thread(target=run, daemon=True).start()


def _archive_count():
    return len(roles.load_contacts().get("contacts") or {})


def toggle_archive():
    """标题栏的「档案」按钮：点一下开，再点一下收。"""
    global archive_win
    if archive_win is None:
        archive_win = archive.ArchiveWindow(on_open_chat=_open_chat_from_archive)
        # 摆屏幕中间并保证整窗可见：面板在右边缘，直接贴过去会跑到屏幕外
        screen = ov.app.primaryScreen().availableGeometry()
        width = min(1000, screen.width() - 80)
        height = min(660, screen.height() - 80)
        archive_win.resize(width, height)
        archive_win.move(screen.left() + (screen.width() - width) // 2,
                         screen.top() + (screen.height() - height) // 2)
    if archive_win.isVisible():
        archive_win.hide()
        ov.set_archive_open(False)
    else:
        archive_win.refresh()
        archive_win.show()
        archive_win.raise_()
        archive_win.activateWindow()
        ov.set_archive_open(True)


def _open_chat_from_archive(chat_key):
    """从档案窗口切到某个会话（只在面板里切，不动聊天软件）。"""
    title = chat_key
    index = ov.chatBox.findText(title)
    if index >= 0:
        ov.chatBox.setCurrentIndex(index)
        ov.set_status(f"{T('已切到')} {title}", "idle")


def _send_text(result):
    """真正要发出去的文本：用 sends（对方语言），不是 candidates（界面显示用）。"""
    sends = result.get("sends") or []
    idx = result.get("best_index") or 0
    if sends:
        return sends[idx] if 0 <= idx < len(sends) else sends[0]
    return result.get("best_reply") or ""


def _chat_key(name):
    """会话名比对用的键：去掉不可见字符（Telegram 标题常带 \u200e）、空白，忽略大小写。"""
    text = str(name or "")
    for ch in ("\u200b", "\u200c", "\u200d", "\u200e", "\u200f", "\ufeff"):
        text = text.replace(ch, "")
    return "".join(text.split()).casefold()


def _autochat_begin(chat, topic, limit, unit, pace):
    """真正开始（不弹框）。dry-run 时不发送，只记录。"""
    autochat.start(chat, topic, limit, unit, pace)
    ov.set_autochat_running(True, T("自主聊天中") + " · " + autochat.summary())
    ov.log(f"[自主聊天] 开始：会话={chat} 上限={limit}{unit} 节奏={pace}"
           + ("（dry-run）" if os.environ.get("JEV_AUTOCHAT_DRYRUN") else ""))


def start_autochat(topic, limit, unit, pace):
    """开启自主聊天：先确认会话，再要一次确认，然后开始跑。"""
    try:
        chat = ov.current_chat()
        live = state.get("chat") or ""   # 真正在被采集的会话（可能和下拉选中项不同）
        if not state.get("hwnd"):
            ov.set_status(T("还没找到聊天窗口，先打开聊天软件"), "warning")
            return
        if not chat:
            ov.set_status(T("还没识别到会话"), "warning")
            return
        answer = QMessageBox.question(
            ov.win, T("自主聊天"),
            T("接下来会自动发送到「{chat}」，最多 {n} {unit}。\n发送前会按人的节奏等待，"
              "随时可以按 Ctrl+Alt+S 停止。\n\n确定开始吗？").format(chat=live or chat, n=limit, unit=unit),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        _autochat_begin(live or chat, topic, limit, unit, pace)
        ov.set_status(T("自主聊天已开始") + " · " + str(live or chat), "success")
    except Exception as exc:
        ov.set_status(T("自主聊天开不起来：") + str(exc)[:80], "error")
        ov.log("[自主聊天] 启动失败：" + str(exc)[:120])


def stop_autochat(reason=""):
    if autochat.active:
        autochat.stop(reason or T("手动停止"))
    ov.set_autochat_running(False)
    ov.autoSwitch.setChecked(False)
    if reason:
        ov.set_status(T("自主聊天已停止：") + str(reason), "warning")
        ov.log("[自主聊天] 停止：" + str(reason))


def _autochat_tick():
    """每轮 tick 调：管上限、会话、窗口，到点就发。"""
    if not autochat.active:
        return
    hwnd = state.get("hwnd")
    if _chat_key(state.get("chat") or ov.current_chat()) != _chat_key(autochat.chat):
        stop_autochat(T("会话变了"))
        return
    if not hwnd or not u32.IsWindow(hwnd):
        stop_autochat(T("聊天窗口不在了"))
        return
    if autochat.exhausted():
        stop_autochat(T("已到上限"))
        return
    ov.update_autochat(T("自主聊天中") + " · " + autochat.summary())
    # 没有待发的句子时，直接看面板上这份结果：只要最后一条是对方说的、且这条还没回过，就排期。
    # 不依赖 results 循环里的 title（那是另一条链路，名字对不上就永远排不上）。
    if not autochat.pending:
        live = state.get("chat") or ov.current_chat()
        info = chat_of(live) if live else {}
        hist = info.get("history") or []
        result = info.get("result") or {}
        last = hist[-1] if hist else None
        if last and last[0] == "her" and _send_text(result):
            marker = f"{len(hist)}|{str(last[1])[:30]}"
            if marker != autochat.marker:
                autochat.marker = marker
                wait = autochat.schedule(_send_text(result), len(str(last[1])))
                ov.update_autochat(T("自主聊天中") + f" · {autochat.summary()} · "
                                   + T("下一句约") + f" {wait:.0f}s")
                ov.log(f"[自主聊天] 排期 {wait:.0f}s：{autochat.pending[:30]}")
    if not autochat.ready():
        return
    text = autochat.take()
    if os.environ.get("JEV_AUTOCHAT_DRYRUN"):
        autochat.count_sent()
        ov.log(f"[自主聊天][dry-run] #{autochat.sent} 本应发送：{text[:40]}")
        return
    try:
        fill(hwnd, state["area"], text, state.get("app_obj"))
        press_enter(hwnd)
    except Exception as exc:
        stop_autochat(str(exc)[:60])
        return
    autochat.count_sent()
    ov.update_autochat(T("自主聊天中") + " · " + autochat.summary())
    ov.log(f"[自主聊天] #{autochat.sent} 已发送：{text[:40]}")
    if autochat.exhausted():
        stop_autochat(T("已到上限"))
        return
    # 等对方下一条再排期
    autochat.pending = ""


def tick():
    try:
        dock()
        drain()
        if os.environ.get("JEV_AUTO_SUMMARY") and not state.get("auto_summary"):
            title = ov.current_chat()
            if title and chat_of(title)["history"]:
                state["auto_summary"] = True  # 调试/截图用：启动后自动总结当前会话一次
                start_summary(title)
        while not update_result.empty():
            latest, url = update_result.get()
            ov.set_update(latest, url)
        while not results.empty():
            kind, r, title, revision = results.get()
            state["busy"] = False
            if state["rerun"]:  # 分析期间又来了新消息，接着跑最新的
                (t, msgs), state["rerun"] = state["rerun"], None
                start_analyze(t, msgs)
                continue
            if revision != chat_of(title)["rev"]:  # 这个会话后来又说话了，这份结果过期了
                ov.set_busy(False)
                continue
            if kind == "ok":
                chat_of(title)["result"] = r  # 先存着；正看着这个会话才立刻贴上去
                if autochat.active and r.get("best_reply"):
                    if _chat_key(title) == _chat_key(autochat.chat):
                        her = next((str(t) for who, t, *_ in reversed(chat_of(title)["history"])
                                    if who == "her"), "")
                        wait = autochat.schedule(_send_text(r), len(her))
                        ov.update_autochat(T("自主聊天中") + f" · {autochat.summary()} · "
                                           + T("下一句约") + f" {wait:.0f}s")
                        ov.log(f"[自主聊天] 排期 {wait:.0f}s：{r['best_reply'][:30]}")
                    else:
                        ov.log(f"[自主聊天] 结果属于「{title}」，锁定的会话是「{autochat.chat}」，不排期")
                if title == ov.current_chat():
                    ov.show(r)
                else:
                    ov.set_busy(False)
            else:
                ov.set_busy(False)
                # 把真实原因露出来：401 说明 key/来源不匹配，超时才是网络。只说"检查网络"会把人带偏。
                reason = " ".join(str(r).split())[:90]
                ov.set_status(f"{T('生成失败')}：{reason}", "error")
                ov.log(r)
        while not portrait_results.empty():
            kind, title, payload = portrait_results.get()
            portrait_busy.discard(title)
            ov.set_portrait_busy(title, False)
            if kind == "ok":
                ov.show_portrait(title, portrait_text(payload), payload.get("updated_at", ""))
            elif title == ov.current_chat():
                ov.set_status(f"{T('画像更新失败')}：{payload}", "warning")
        _autochat_tick()
        while not psych_results.empty():
            kind, title, payload = psych_results.get()
            psych_busy.discard(title)
            ov.set_psych_deep_busy(title, False)
            if kind == "ok":
                ov.show_psych_deep(title, payload)
            else:
                ov.show_psych_deep(title, T("解读失败：") + str(payload)[:80])
        _maybe_auto_portrait()
        while not summary_results.empty():
            kind, title, payload, revision = summary_results.get()
            summary_busy.discard(title)
            ov.set_summary_busy(title, False)
            if kind == "ok":
                text = to_text(payload)
                summaries[title] = {"text": text, "rev": revision}
                if title == ov.current_chat():
                    ov.show_summary(title, text, stale=False)
            elif title == ov.current_chat():
                ov.set_summary_error(title, payload[:120])
    except Exception as exc:
        traceback.print_exc()
        try:
            ov.log("[tick 异常] " + str(exc)[:120])
        except Exception:
            pass  # 一帧出错不退出
    ov.after(50, tick)


if __name__ == "__main__":  # Windows 的 spawn 会让子进程重新执行本文件，没这行就无限套娃开进程
    multiprocessing.freeze_support()  # 打包成 exe 后 spawn 出来的子进程会重跑一遍 exe，没这行就无限弹界面
    dpi_aware()  # 必须在建窗口和截图之前：200% 缩放下只 SetProcessDPIAware 会拿到半分辨率
    net_msg = net.setup()  # 探一遍本地代理：TUN 下个别域名 TLS 走不通，走代理端口才行
    q = multiprocessing.Queue()
    capture_on = multiprocessing.Event()  # 父子进程共用的开关，置位=采集
    debug_on = multiprocessing.Event()  # 同上，置位=子进程往队列里送整帧给调试窗
    child = dbg = None
    archive_win = None
    docked = None  # 上次贴靠用的窗口矩形；窗口没动就不用重新贴
    ov = Overlay(on_fill=fill_reply, on_toggle_capture=on_toggle_capture,
                 on_target_change=on_target_change, on_toggle_debug=set_debug,
                 on_language_changed=on_language_changed, on_summary=start_summary, on_portrait=start_portrait, on_psych_deep=start_psych_deep,
                 on_autochat_start=start_autochat, on_autochat_stop=stop_autochat,
                 on_archive=toggle_archive,
                 result_of=lambda t: chats.get(t, {}).get("result"))
    ov.log("[网络] " + net_msg)
    ov.set_archive_count(_archive_count())
    if os.environ.get("JEV_AUTOCHAT"):  # 调试/截图用：启动就展开自主聊天配置卡
        QTimer.singleShot(700, lambda: ov.autoSwitch.setChecked(True))
    if os.environ.get("JEV_AUTOCHAT_DRYRUN"):  # 调试用：自动开始一轮 dry-run
        def _try_start_dry():
            live = state.get("chat") or ov.current_chat()
            if live:
                ov.autoSwitch.setChecked(True)
                _autochat_begin(live, "测试主题", 3, "条", "快一点")
            else:
                QTimer.singleShot(2000, _try_start_dry)
        QTimer.singleShot(2500, _try_start_dry)
    if os.environ.get("JEV_TEST_AUTOSTART"):  # 调试用：直接走一遍 start_autochat
        QTimer.singleShot(1500, lambda: start_autochat("测试主题", 2, "条", "自然"))
    if os.environ.get("JEV_OPEN_ARCHIVE"):  # 调试/截图用：启动就打开档案窗口
        QTimer.singleShot(900, toggle_archive)
    try:
        state["hwnd"], found = find_chat_hwnd()
        state["app"], state["app_obj"] = found.key, found
    except RuntimeError:
        ov.set_capture(False, "未找到聊天窗口，打开后再开启采集")
    else:
        dock()  # 先贴到聊天窗口旁边再开采集，别让面板先闪到屏幕右上角再跳过来
        capture_on.set()
        child = spawn_worker()
    if settings.debug_view():  # 上次开着就直接开回来
        set_debug(True)
    if integrity_rid() and integrity_rid() < 0x2000:
        # 被低权限父进程（沙箱、脚本、别的程序的文件链接）拉起来的：Windows 不允许它操作
        # Telegram 这种 MEDIUM 窗口的鼠标键盘，「填入」必然失败——启动就说清楚，别等用户点了才发现
        ov.set_status("本程序以受限权限启动，填入会被系统拦截；请从资源管理器双击启动", "warning")
    if not settings.has_jev_key():
        ov.set_status("请先在设置中配置模型", "warning")
        ov.after(0, ov.open_settings)
    if settings.check_update() and update.parse_version(VERSION):  # 开发版没有版本号，不查也不烦源码用户
        threading.Thread(target=check_update_bg, daemon=True).start()
    ov.after(50, tick)
    try:
        ov.run()
    finally:
        if child is not None:
            child.terminate()
