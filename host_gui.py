"""Visible personal host; first-time opt-in, then auto-wait on application launch."""
import asyncio
import ctypes
import os
import platform
import queue
import sys
import threading
import time
import tkinter as tk
from urllib.parse import urlsplit
from tkinter import ttk, messagebox
import webbrowser
import keyring
import host
import self_update
from build_info import BUILD_RUN_ID

URL = 'https://pc-link-remote.onrender.com'
SERVICE = 'PC-LINK personal desktop'
ACCOUNT = URL
BG = '#10141c'
PANEL = '#1b2330'
LINE = '#303b4a'
TEXT = '#edf2f8'
MUTED = '#9eacc0'
BLUE = '#427ff5'
GREEN = '#58d6a0'
AMBER = '#f2c36e'
RED = '#ff9a9a'
FONT = 'Segoe UI' if platform.system() == 'Windows' else 'Helvetica Neue'

def is_windows_admin():
    if platform.system() != 'Windows':
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

def wait_for_parent():
    if platform.system() != 'Windows' or '--wait-parent' not in sys.argv:
        return
    try:
        pid=int(sys.argv[sys.argv.index('--wait-parent')+1])
        if pid<=0:return
        kernel=ctypes.windll.kernel32
        kernel.OpenProcess.argtypes=[ctypes.c_uint32,ctypes.c_bool,ctypes.c_uint32]
        kernel.OpenProcess.restype=ctypes.c_void_p
        kernel.WaitForSingleObject.argtypes=[ctypes.c_void_p,ctypes.c_uint32]
        kernel.CloseHandle.argtypes=[ctypes.c_void_p]
        handle=kernel.OpenProcess(0x00100000,False,pid)
        if handle:
            try:kernel.WaitForSingleObject(handle,15000)
            finally:kernel.CloseHandle(handle)
    except (ValueError,IndexError):
        pass

def valid_password(value):
    return isinstance(value,str) and 20 <= len(value) <= 128 and value.isascii()

async def session(password, events, cancel):
    async def watch_stop():
        while not cancel.is_set():
            await asyncio.sleep(.1)
    task = asyncio.create_task(host.wait_continuously(URL,password,
        notify=lambda kind,value: events.put((kind,value))))
    stopper = asyncio.create_task(watch_stop())
    try:
        done,_ = await asyncio.wait((task,stopper),return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            await task
    finally:
        task.cancel()
        stopper.cancel()
        await asyncio.gather(task,stopper,return_exceptions=True)

class ScreenroomPageLauncher:
    """Open the authenticated local sharing page, never grant capture permission."""
    def __init__(self, opener=None, clock=None):
        self.opener = opener or webbrowser.open
        self.clock = clock or time.monotonic
        self.last_url = None
        self.last_attempt = None

    def open(self, url, *, automatic=False):
        try:
            parsed = urlsplit(url)
            if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or
                    parsed.port is None or parsed.username or parsed.password or
                    parsed.query or parsed.fragment or not parsed.path.endswith('/')):
                return False
        except (TypeError, ValueError):
            return False
        now = self.clock()
        if automatic and (url == self.last_url or
                self.last_attempt is not None and now - self.last_attempt < 30):
            return False
        self.last_url = url
        self.last_attempt = now
        try:
            return bool(self.opener(url, new=2))
        except Exception:
            return False


class HostWindow:
    def __init__(self,root):
        self.root=root
        self.events=queue.Queue()
        self.cancel=None
        self.thread=None
        self.closing=False
        self.running=False
        self.error=False
        self.saved=False
        self.active_password=None
        self.store_requested=False
        root.title('PC-LINK')
        root.geometry('580x740')
        root.minsize(480,680)
        root.configure(bg=BG)
        root.protocol('WM_DELETE_WINDOW',self.close)
        style=ttk.Style(root)
        style.theme_use('clam')
        style.configure('Primary.TButton',background=BLUE,foreground='white',bordercolor=BLUE,
            lightcolor=BLUE,darkcolor=BLUE,padding=(14,11),font=(FONT,11,'bold'))
        style.map('Primary.TButton',background=[('disabled','#344154'),('active','#508dfc')],foreground=[('disabled',MUTED)])
        style.configure('Quiet.TButton',background=PANEL,foreground=TEXT,bordercolor=LINE,
            lightcolor=PANEL,darkcolor=PANEL,padding=(12,9),font=(FONT,10))
        style.map('Quiet.TButton',background=[('active','#293545')],foreground=[('disabled',MUTED)])
        style.configure('Stop.TButton',background='#392830',foreground=RED,bordercolor='#6b414d',
            lightcolor='#392830',darkcolor='#392830',padding=(12,11),font=(FONT,11,'bold'))
        style.map('Stop.TButton',background=[('active','#56313d'),('disabled','#242a35')],foreground=[('disabled',MUTED)])
        style.configure('Private.TEntry',fieldbackground=BG,foreground=TEXT,insertcolor=TEXT,bordercolor=LINE,padding=10)
        outer=tk.Frame(root,bg=BG,padx=28,pady=24)
        outer.pack(fill='both',expand=True)
        top=tk.Frame(outer,bg=BG)
        top.pack(fill='x')
        logo=tk.Canvas(top,width=48,height=48,bg=BG,highlightthickness=0)
        logo.pack(side='left',padx=(0,13))
        logo.create_rectangle(2,2,46,46,fill='#213657',outline='')
        logo.create_rectangle(10,11,38,31,outline='#a8c9ff',width=2)
        logo.create_line(24,31,24,37,12,37,36,37,fill='#a8c9ff',width=2)
        titles=tk.Frame(top,bg=BG)
        titles.pack(side='left',fill='x',expand=True)
        tk.Label(titles,text='PC-LINK',bg=BG,fg=TEXT,font=(FONT,23,'bold'),anchor='w').pack(fill='x')
        tk.Label(titles,text='Personal Remote Desktop',bg=BG,fg=MUTED,font=(FONT,10),anchor='w').pack(fill='x')
        tk.Label(top,text=f'0.6.6 · {BUILD_RUN_ID}' if BUILD_RUN_ID else '0.6.6',bg=BG,fg=MUTED,font=(FONT,10)).pack(side='right')
        status_card=tk.Frame(outer,bg=PANEL,highlightbackground=LINE,highlightthickness=1,padx=20,pady=20)
        status_card.pack(fill='x',pady=(25,16))
        self.chip=tk.Label(status_card,text='●  停止中',bg=PANEL,fg=MUTED,font=(FONT,11,'bold'),anchor='w')
        self.chip.pack(fill='x')
        self.headline=tk.Label(status_card,text='PCを準備しています',bg=PANEL,fg=TEXT,font=(FONT,19,'bold'),anchor='w')
        self.headline.pack(fill='x',pady=(12,8))
        self.detail=tk.Label(status_card,text='初回の本人認証を確認しています。',bg=PANEL,fg=MUTED,
            font=(FONT,11),anchor='w',justify='left',wraplength=420)
        self.detail.pack(fill='x')
        self.setup=tk.Frame(outer,bg=BG)
        self.setup.pack(fill='x')
        tk.Label(self.setup,text='初回設定',bg=BG,fg=TEXT,font=(FONT,12,'bold'),anchor='w').pack(fill='x')
        tk.Label(self.setup,text='Renderで設定した本人用パスワードを入力してください。',bg=BG,fg=MUTED,
            font=(FONT,10),wraplength=450,justify='left',anchor='w').pack(fill='x',pady=(5,8))
        self.password=tk.StringVar()
        self.entry=ttk.Entry(self.setup,textvariable=self.password,show='*',style='Private.TEntry')
        self.entry.pack(fill='x')
        self.entry.bind('<Return>',lambda _: self.start_from_entry())
        self.start_button=ttk.Button(self.setup,text='保存して自動待機を開始',style='Primary.TButton',command=self.start_from_entry)
        self.start_button.pack(fill='x',pady=(10,0))
        self.actions=tk.Frame(outer,bg=BG)
        self.actions.pack(fill='x',pady=(12,0))
        self.resume_button=ttk.Button(self.actions,text='待機を再開',style='Primary.TButton',command=self.resume,state='disabled')
        self.resume_button.pack(side='left',fill='x',expand=True,padx=(0,5))
        self.stop_button=ttk.Button(self.actions,text='共有・待機を停止',style='Stop.TButton',command=self.stop,state='disabled')
        self.stop_button.pack(side='left',fill='x',expand=True,padx=(5,0))
        if platform.system() == 'Windows':
            self.update_button=ttk.Button(outer,text='最新版にアップデート',style='Quiet.TButton',command=self.update)
            self.update_button.pack(fill='x',pady=(9,0))
            self.update_note=tk.Label(outer,text='',bg=BG,fg=MUTED,font=(FONT,10),anchor='w')
            self.update_note.pack(fill='x')
            self.admin_button=ttk.Button(outer,text='管理者として再起動',style='Quiet.TButton',command=self.restart_as_admin,
                state='disabled' if is_windows_admin() else 'normal')
            self.admin_button.pack(fill='x',pady=(9,0))
            self.admin_note=tk.Label(outer,text='管理者権限で実行中' if is_windows_admin() else 'PC側でUACの承認が必要です。',
                bg=BG,fg=MUTED,font=(FONT,10),anchor='w')
            self.admin_note.pack(fill='x')
        self.screenroom_url=None
        self.screenroom_launcher=ScreenroomPageLauncher()
        self.screenroom_default=tk.BooleanVar(value=True)
        tk.Checkbutton(outer,text='Webページ方式を優先（接続時に自動で開く）',
            variable=self.screenroom_default,bg=BG,fg=TEXT,selectcolor=PANEL,
            activebackground=BG,activeforeground=TEXT,anchor='w',
            font=(FONT,10),command=self.screenroom_preference_changed).pack(fill='x',pady=(9,0))
        self.screenroom_button=ttk.Button(outer,text='Screenroom方式で画面共有',style='Primary.TButton',
            command=self.open_screenroom_page,state='disabled')
        self.screenroom_button.pack(fill='x',pady=(4,0))
        ttk.Button(outer,text='PC-LINKのWebサイトを開く',style='Quiet.TButton',command=lambda:webbrowser.open(URL)).pack(fill='x',pady=(9,0))
        ttk.Button(self.setup,text='初回設定方法を開く',style='Quiet.TButton',command=lambda:webbrowser.open('https://github.com/morigu812-svg/PC-LINK#初回設定')).pack(fill='x',pady=(6,0))
        self.forget_button=ttk.Button(outer,text='保存した認証情報を削除',style='Quiet.TButton',command=self.forget,state='disabled')
        self.forget_button.pack(fill='x',pady=(9,0))
        tk.Label(outer,text='本人認証済みの端末のみ接続できます。アプリを閉じると停止します。',
            bg=BG,fg=MUTED,font=(FONT,10),wraplength=450,justify='left',anchor='w').pack(fill='x',pady=(14,0))
        root.after(80,self.poll)
        root.after(150,self.load_saved)

    def status(self,kind,detail):
        titles={'waiting':('●  オンライン',GREEN,'接続待機中'),
                'sharing':('●  共有中',GREEN,'リモート接続中'),
                'starting':('●  接続中',AMBER,'準備しています'),
                'stopped':('●  停止中',MUTED,'待機を停止しました'),
                'setup':('●  初回設定',AMBER,'本人認証が必要です'),
                'error':('●  エラー',RED,'接続できません')}
        label,color,title=titles.get(kind,titles['starting'])
        self.chip.configure(text=label,fg=color)
        self.headline.configure(text=title)
        self.detail.configure(text=detail)

    def show_setup(self,show):
        if show:
            if not self.setup.winfo_ismapped():
                self.setup.pack(fill='x',before=self.actions)
        else:
            self.setup.pack_forget()

    def load_saved(self):
        if self.running or self.closing or (self.thread and self.thread.is_alive()):
            return
        try:
            value=keyring.get_password(SERVICE,ACCOUNT)
        except Exception:
            self.show_setup(True)
            self.status('setup','OSの認証情報ストアが利用できません。入力して開始できますが、次回起動時も入力が必要です。')
            return
        if valid_password(value):
            self.saved=True
            self.forget_button.configure(state='normal')
            self.show_setup(False)
            self.launch(value,False)
        else:
            self.saved=False
            self.show_setup(True)
            self.status('setup','最初の一度だけ、本人用パスワードを登録してください。')

    def start_from_entry(self):
        if self.running or self.closing or (self.thread and self.thread.is_alive()):
            return
        value=self.password.get()
        if not valid_password(value):
            messagebox.showinfo('本人認証','20〜128文字の半角パスワードを入力してください。',parent=self.root)
            return
        self.password.set('')
        self.launch(value,True)

    def launch(self,password,store):
        if self.running or self.closing or (self.thread and self.thread.is_alive()):
            return
        self.running=True
        self.error=False
        self.active_password=password
        self.store_requested=store
        self.cancel=threading.Event()
        self.start_button.configure(state='disabled')
        self.resume_button.configure(state='disabled')
        self.stop_button.configure(state='normal')
        self.forget_button.configure(state='disabled')
        self.entry.configure(state='disabled')
        self.show_setup(False)
        self.status('starting','接続サーバーを確認しています…')
        def worker():
            try:
                asyncio.run(session(password,self.events,self.cancel))
            except host.HostAuthError as exc:
                self.events.put(('auth_error',str(exc)))
            except Exception as exc:
                self.events.put(('error',f'{type(exc).__name__}: {exc}'))
            finally:
                self.events.put(('finished',''))
        self.thread=threading.Thread(target=worker,daemon=True)
        self.thread.start()

    def resume(self):
        if self.saved and not self.error:
            self.load_saved()
        else:
            self.show_setup(True)
            self.status('setup','本人用パスワードを入力してください。')

    def update(self):
        if not getattr(sys,'frozen',False) or BUILD_RUN_ID <= 0:
            self.update_note.configure(text='配布版のアプリから更新できます。')
            return
        self.update_button.configure(state='disabled')
        self.update_note.configure(text='最新版を確認しています…')
        def worker():
            try:
                result=self_update.download_verified(BUILD_RUN_ID,
                    progress=lambda message:self.events.put(('update_progress',message)))
                self.events.put(('update_ready',result) if result else ('update_current','最新版です。'))
            except Exception as exc:
                self.events.put(('update_error',f'更新できませんでした: {type(exc).__name__} {str(exc)[:100]}'))
        threading.Thread(target=worker,daemon=True).start()

    def restart_as_admin(self):
        if platform.system() != 'Windows' or is_windows_admin():
            return
        if not getattr(sys,'frozen',False):
            self.admin_note.configure(text='配布版のアプリで利用できます。')
            return
        shell=ctypes.windll.shell32.ShellExecuteW
        shell.argtypes=[ctypes.c_void_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_wchar_p,ctypes.c_int]
        shell.restype=ctypes.c_void_p
        previous=os.environ.get('PYINSTALLER_RESET_ENVIRONMENT')
        os.environ['PYINSTALLER_RESET_ENVIRONMENT']='1'
        try:
            result=shell(None,'runas',sys.executable,f'--wait-parent {os.getpid()}',None,1)
        finally:
            if previous is None:os.environ.pop('PYINSTALLER_RESET_ENVIRONMENT',None)
            else:os.environ['PYINSTALLER_RESET_ENVIRONMENT']=previous
        if not result or result<=32:
            self.admin_note.configure(text='管理者権限での起動が承認されませんでした。')
            return
        self.close()

    def stop(self):
        if self.cancel:
            self.cancel.set()
        self.stop_button.configure(state='disabled')
        self.screenroom_url=None
        self.screenroom_button.configure(state='disabled')
        self.status('stopped','通信と画面の共有を終了しています…')

    def forget(self):
        if self.running or (self.thread and self.thread.is_alive()):
            return
        try:
            keyring.delete_password(SERVICE,ACCOUNT)
        except keyring.errors.PasswordDeleteError:
            pass
        except Exception as exc:
            messagebox.showerror('削除できませんでした',str(exc),parent=self.root)
            return
        self.saved=False
        self.forget_button.configure(state='disabled')
        self.show_setup(True)
        self.status('setup','保存した認証情報を削除しました。')

    def close(self):
        self.closing=True
        self.stop()
        if not self.thread or not self.thread.is_alive():
            self.root.destroy()

    def open_screenroom_page(self, automatic=False, expected_url=None):
        url=self.screenroom_url
        if (not url or self.closing or not self.cancel or self.cancel.is_set() or
                (expected_url is not None and url != expected_url) or
                (automatic and not self.screenroom_default.get())):
            return
        opened=self.screenroom_launcher.open(url,automatic=automatic)
        if not opened and not automatic:
            messagebox.showinfo('Screenroom','ブラウザを開けませんでした。もう一度お試しください。',parent=self.root)

    def screenroom_preference_changed(self):
        if self.screenroom_default.get():
            self.open_screenroom_page(automatic=True)

    def poll(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='screenroom_url':
                    self.screenroom_url=value if self.cancel and not self.cancel.is_set() else None
                    self.screenroom_button.configure(state='normal' if self.screenroom_url else 'disabled')
                    if self.screenroom_url and self.screenroom_default.get():
                        # Defer until the event queue is drained; a disconnected
                        # session must not open its now-expired sharing page.
                        url=self.screenroom_url
                        self.root.after_idle(lambda expected=url:self.open_screenroom_page(automatic=True,expected_url=expected))
                elif kind=='update_progress':
                    self.update_note.configure(text=value)
                elif kind=='update_current':
                    self.update_note.configure(text=value)
                    self.update_button.configure(state='normal')
                elif kind=='update_error':
                    self.update_note.configure(text=value)
                    self.update_button.configure(state='normal')
                elif kind=='update_ready':
                    try:
                        self_update.start_installer(value[1],sys.executable)
                    except Exception as exc:
                        self.update_note.configure(text=f'更新を開始できませんでした: {type(exc).__name__}')
                        self.update_button.configure(state='normal')
                    else:
                        self.update_note.configure(text='更新を適用しています…')
                        self.close()
                elif kind=='finished':
                    self.running=False
                    self.active_password=None
                    self.store_requested=False
                    self.stop_button.configure(state='disabled')
                    if not self.saved or self.error:
                        self.show_setup(True)
                    if not self.error:
                        self.status('stopped','待機・画面共有を停止しました。')
                elif kind in ('auth_error','error'):
                    self.error=True
                    if kind=='auth_error':
                        self.show_setup(True)
                    self.status('error',value[:220])
                elif self.cancel and not self.cancel.is_set():
                    if kind=='waiting':
                        if self.store_requested and self.active_password:
                            try:
                                keyring.set_password(SERVICE,ACCOUNT,self.active_password)
                                self.saved=True
                            except Exception:
                                value += '（認証情報を保存できませんでした）'
                            self.store_requested=False
                        self.status('waiting',value)
                    elif kind=='sharing':
                        self.status('sharing',value)
                    elif kind=='status':
                        if value=='WebRTC: connected':
                            self.status('sharing','認証済み端末から操作できます。')
                        else:
                            self.status('starting',value)
                    elif kind=='stopped':
                        self.status('starting',value)
        except queue.Empty:
            pass
        alive=self.thread and self.thread.is_alive()
        if self.closing and not alive:
            self.root.destroy()
            return
        if not self.running and not alive:
            self.start_button.configure(state='normal')
            self.entry.configure(state='normal')
            self.resume_button.configure(state='normal')
            self.forget_button.configure(state='normal' if self.saved else 'disabled')
        self.root.after(80,self.poll)

def main():
    if '--self-test' in sys.argv:
        host.configure_platform()
        assert host.url_for(URL)=='wss://pc-link-remote.onrender.com/ws'
        assert tk.Tcl().eval('info patchlevel')
        # Exercise both Python TLS and the WebRTC cryptography backend in the bundle.
        import ssl
        from cryptography.hazmat.backends.openssl.backend import backend
        from aiortc import RTCCertificate
        assert ssl.create_default_context().check_hostname
        assert backend.openssl_version_text()
        certificate = RTCCertificate.generateCertificate()
        assert certificate.getFingerprints()
        import av
        from fractions import Fraction
        from video_encoder import configure, DesktopH264Encoder
        configure()
        encoder=DesktopH264Encoder()
        frame=av.VideoFrame(1920,1080,'yuv420p')
        for plane in frame.planes:plane.update(bytes(plane.buffer_size))
        frame.pts=0;frame.time_base=Fraction(1,90000)
        payloads,_=encoder.encode(frame,True)
        assert payloads
        if platform.system()=='Windows':
            import pyaudiowpatch
            assert hasattr(pyaudiowpatch.PyAudio,'get_default_wasapi_loopback')
            assert BUILD_RUN_ID > 0 or not getattr(sys,'frozen',False)
        assert valid_password('test-only-strong-password-1234')
        assert not valid_password('short')
        return
    host.configure_platform()
    wait_for_parent()
    root=tk.Tk()
    # Select the native credential backend instead of a fallback file store.
    try:
        if platform.system() == 'Windows':
            from keyring.backends.Windows import WinVaultKeyring
            keyring.set_keyring(WinVaultKeyring())
        elif platform.system() == 'Darwin':
            from keyring.backends.macOS import Keyring
            keyring.set_keyring(Keyring())
    except Exception:
        from keyring.backends.fail import Keyring as FailKeyring
        keyring.set_keyring(FailKeyring())
    # The distributed application always uses the original Render/WebRTC UI.
    # Never load direct-mode credentials or start a local HTTPS listener.
    HostWindow(root)
    root.mainloop()

if __name__=='__main__':
    main()
