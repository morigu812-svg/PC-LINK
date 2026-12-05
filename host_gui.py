"""Visible, manually started PC-LINK host. No unattended access."""
import asyncio
import queue
import sys
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser
import host

URL = 'https://pc-link-remote.onrender.com'

async def session(events, answers, cancel):
    async def approve(expected):
        events.put(('approval', 'iPadの確認番号を入力して許可してください。'))
        try:
            async def read():
                while not cancel.is_set():
                    try:
                        answer = answers.get_nowait()
                        return isinstance(answer, str) and answer == expected
                    except queue.Empty:
                        await asyncio.sleep(.1)
                return False
            return await asyncio.wait_for(read(), timeout=40)
        except asyncio.TimeoutError:
            events.put(('status', '接続承認の期限が切れました。'))
            return False
        finally:
            events.put(('approval_done', ''))

    async def wait_for_stop():
        while not cancel.is_set():
            await asyncio.sleep(.1)

    task = asyncio.create_task(host.run(URL, approve=approve,
        notify=lambda kind, value: events.put((kind, value))))
    stopper = asyncio.create_task(wait_for_stop())
    try:
        done, _ = await asyncio.wait((task, stopper), return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            await task
    finally:
        task.cancel()
        stopper.cancel()
        await asyncio.gather(task, stopper, return_exceptions=True)

class HostWindow:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.answers = None
        self.cancel = None
        self.thread = None
        self.approval = False
        self.closing = False
        self.error = False
        self.final_status = None
        root.title('PC-LINK')
        root.geometry('520x490')
        root.minsize(460, 460)
        root.protocol('WM_DELETE_WINDOW', self.close)
        style = ttk.Style(root)
        style.configure('Heading.TLabel', font=('TkDefaultFont', 21, 'bold'))
        style.configure('Code.TLabel', font=('TkFixedFont', 25, 'bold'))
        panel = ttk.Frame(root, padding=24)
        panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='PC-LINK', style='Heading.TLabel').pack(anchor='w')
        ttk.Label(panel, text='Remote Desktop · Preview 0.2.2').pack(anchor='w', pady=(0, 18))
        self.state = tk.StringVar(value='停止中 · 画面は共有されていません')
        ttk.Label(panel, textvariable=self.state, wraplength=440).pack(anchor='w', fill='x', pady=(0, 12))
        ttk.Label(panel, text='iPadに入力する接続コード').pack(anchor='w')
        self.code = tk.StringVar(value='---- ---- ----')
        ttk.Label(panel, textvariable=self.code, style='Code.TLabel').pack(anchor='w', pady=(4, 8))
        self.copy = ttk.Button(panel, text='コードをコピー', command=self.copy_code, state='disabled')
        self.copy.pack(anchor='w')
        ttk.Separator(panel).pack(fill='x', pady=16)
        self.verify = tk.StringVar()
        ttk.Label(panel, text='iPadに表示された6桁の確認番号').pack(anchor='w')
        self.entry = ttk.Entry(panel, textvariable=self.verify, state='disabled', width=18)
        self.entry.pack(anchor='w', pady=(6, 8))
        self.entry.bind('<Return>', lambda _: self.answer(True))
        approval_buttons = ttk.Frame(panel)
        approval_buttons.pack(fill='x')
        self.allow = ttk.Button(approval_buttons, text='画面と操作を許可', command=lambda: self.answer(True), state='disabled')
        self.allow.pack(side='left')
        self.deny = ttk.Button(approval_buttons, text='拒否', command=lambda: self.answer(False), state='disabled')
        self.deny.pack(side='left', padx=8)
        ttk.Label(panel, text='必ず自分のiPadに表示された番号を入力してください。', wraplength=440).pack(anchor='w', pady=8)
        ttk.Separator(panel).pack(fill='x', pady=10)
        controls = ttk.Frame(panel)
        controls.pack(fill='x')
        self.start_button = ttk.Button(controls, text='接続待機を開始', command=self.start)
        self.start_button.pack(side='left')
        self.stop_button = ttk.Button(controls, text='共有を停止', command=self.stop, state='disabled')
        self.stop_button.pack(side='left', padx=8)
        ttk.Button(panel, text='Webサイトを開く', command=lambda: webbrowser.open(URL)).pack(anchor='w', pady=(10, 0))
        root.after(80, self.poll)

    def copy_code(self):
        value = self.code.get()
        if len(value) == 14 and value[0] != '-':
            self.root.clipboard_clear()
            self.root.clipboard_append(value)

    def set_approval(self, active):
        self.approval = active
        state = 'normal' if active else 'disabled'
        self.entry.configure(state=state)
        self.allow.configure(state=state)
        self.deny.configure(state=state)
        self.verify.set('')
        if active:
            self.entry.focus_set()

    def answer(self, allow):
        if not self.approval or self.answers is None:
            return
        value = self.verify.get().strip()
        if allow and (len(value) != 6 or not value.isascii() or not value.isdigit()):
            messagebox.showinfo('確認番号', 'iPadに表示された6桁の数字を入力してください。', parent=self.root)
            return
        self.answers.put(value if allow else None)
        self.set_approval(False)
        self.state.set('承認を確認中…' if allow else '接続を拒否しています…')

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.error = False
        self.final_status = None
        self.answers = queue.Queue()
        self.cancel = threading.Event()
        self.code.set('---- ---- ----')
        self.copy.configure(state='disabled')
        self.set_approval(False)
        self.start_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.state.set('接続サーバーに接続中…')
        def worker():
            try:
                asyncio.run(session(self.events, self.answers, self.cancel))
            except Exception as exc:
                self.events.put(('error', f'{type(exc).__name__}: {exc}'))
            finally:
                self.events.put(('finished', ''))
        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def stop(self):
        if self.cancel:
            self.cancel.set()
        self.set_approval(False)
        self.copy.configure(state='disabled')
        self.stop_button.configure(state='disabled')
        self.state.set('共有を停止しています…')

    def close(self):
        self.closing = True
        self.stop()
        if not self.thread or not self.thread.is_alive():
            self.root.destroy()

    def poll(self):
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'code' and not self.cancel.is_set():
                    self.code.set(value)
                    self.copy.configure(state='normal')
                    self.state.set('接続待機中 · まだ共有されていません')
                elif kind == 'approval' and not self.cancel.is_set():
                    self.set_approval(True)
                    self.state.set(value)
                elif kind == 'approval_done':
                    self.set_approval(False)
                elif kind in ('status', 'sharing', 'stopped'):
                    if kind == 'sharing':
                        self.state.set('共有中 · PCの画面と操作を許可しました')
                        self.copy.configure(state='disabled')
                    elif kind == 'status' and value == 'WebRTC: connected':
                        self.state.set('共有中 · 停止するには下のボタンを押してください')
                    else:
                        self.state.set(value)
                        if kind == 'stopped':
                            self.final_status = value
                elif kind == 'error':
                    self.error = True
                    self.state.set('エラー · ' + value[:220])
                    if not self.closing:
                        messagebox.showerror('接続できませんでした', value, parent=self.root)
                elif kind == 'finished':
                    self.code.set('---- ---- ----')
                    self.copy.configure(state='disabled')
                    self.set_approval(False)
                    self.stop_button.configure(state='disabled')
                    if not self.error:
                        self.state.set(self.final_status or '停止中 · 画面は共有されていません')
        except queue.Empty:
            pass
        if self.closing and (not self.thread or not self.thread.is_alive()):
            self.root.destroy()
        else:
            if self.thread and not self.thread.is_alive() and self.stop_button.instate(['disabled']):
                self.start_button.configure(state='normal')
            self.root.after(80, self.poll)

def main():
    if '--self-test' in sys.argv:
        host.configure_platform()
        assert host.url_for(URL) == 'wss://pc-link-remote.onrender.com/ws'
        assert tk.Tcl().eval('info patchlevel')
        return
    host.configure_platform()
    root = tk.Tk()
    HostWindow(root)
    root.mainloop()

if __name__ == '__main__':
    main()
