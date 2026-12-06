"""Opt-in public-domain HTTPS host. Runs only while its visible window is open."""
import asyncio
import json
import queue
import secrets
import threading
import tkinter as tk
from tkinter import ttk,filedialog,messagebox
from pathlib import Path
import webbrowser
import keyring
from direct_server import serve,domain_name

SERVICE='PC-LINK direct HTTPS'
ACCOUNT='owner'
CONFIG=Path.home()/'.pc-link'/'direct.json'

class DirectWindow:
    def __init__(self,root):
        self.root=root;self.events=queue.Queue();self.worker=None;self.cancel=None;self.closing=False
        root.title('PC-LINK 0.6.1 — 自前HTTPS');root.geometry('600x540');root.minsize(480,500)
        root.protocol('WM_DELETE_WINDOW',self.close)
        frame=ttk.Frame(root,padding=22);frame.pack(fill='both',expand=True)
        ttk.Label(frame,text='PC-LINK　自前サーバー',font=('TkDefaultFont',19,'bold')).pack(anchor='w')
        ttk.Label(frame,text='外出先からドメイン名で直接接続。外部中継・有料APIなし。\\n自分が管理する公開ドメインと有効なHTTPS証明書を設定してください。',wraplength=520,justify='left').pack(anchor='w',pady=(8,16))
        self.fields={}
        for name,label in [('domain','公開ドメイン名（HTTPS・ポートなし）'),('cert','証明書チェーン PEM'),('key','秘密鍵 PEM')]:
            ttk.Label(frame,text=label).pack(anchor='w')
            row=ttk.Frame(frame);row.pack(fill='x',pady=(2,9))
            var=tk.StringVar();self.fields[name]=var
            ttk.Entry(row,textvariable=var).pack(side='left',fill='x',expand=True)
            if name!='domain':ttk.Button(row,text='選択',command=lambda v=var:v.set(filedialog.askopenfilename(parent=root) or v.get())).pack(side='left',padx=(6,0))
        ttk.Label(frame,text='本人用パスワード（24文字以上・半角）').pack(anchor='w')
        self.password=tk.StringVar()
        row=ttk.Frame(frame);row.pack(fill='x',pady=(2,8))
        ttk.Entry(row,textvariable=self.password,show='*').pack(side='left',fill='x',expand=True)
        ttk.Button(row,text='生成',command=lambda:self.password.set(secrets.token_urlsafe(32))).pack(side='left',padx=4)
        ttk.Button(row,text='コピー',command=self.copy_password).pack(side='left')
        self.auto=tk.BooleanVar(value=False)
        ttk.Checkbutton(frame,text='次回アプリ起動時も自動で待機（保存に同意）',variable=self.auto).pack(anchor='w')
        row=ttk.Frame(frame);row.pack(fill='x',pady=12)
        self.start_button=ttk.Button(row,text='HTTPS待機を開始',command=self.start);self.start_button.pack(side='left',fill='x',expand=True)
        self.stop_button=ttk.Button(row,text='共有を停止',command=self.stop,state='disabled');self.stop_button.pack(side='left',padx=8)
        self.status=tk.StringVar(value='停止中 — ルーターやファイアウォールは自動設定しません。')
        ttk.Label(frame,textvariable=self.status,wraplength=520,justify='left').pack(anchor='w',pady=(0,9))
        self.link=ttk.Button(frame,text='ブラウザで開く',command=self.open_site,state='disabled');self.link.pack(fill='x')
        self.url=None
        ttk.Label(frame,text='証明書はブラウザが信頼できるものを使用。PCの画面は本人認証後にだけ共有されます。',wraplength=520).pack(anchor='w',pady=(10,0))
        root.after(100,self.poll)
        root.after(200,self.load)
    def copy_password(self):
        self.root.clipboard_clear();self.root.clipboard_append(self.password.get())
    def load(self):
        try:
            data=json.loads(CONFIG.read_text(encoding='utf-8'))
            for k,v in self.fields.items():v.set(data.get(k,''))
            self.auto.set(data.get('auto') is True)
            if self.auto.get():
                value=keyring.get_password(SERVICE,ACCOUNT)
                if value:self.password.set(value);self.start(saved=True)
        except Exception:pass
    def start(self,saved=False):
        if self.worker and self.worker.is_alive():return
        try:
            domain=domain_name(self.fields['domain'].get())
            cert=self.fields['cert'].get();key=self.fields['key'].get();pw=self.password.get()
            if not cert or not key or not 24<=len(pw)<=128 or not pw.isascii() or not pw.isprintable():
                raise ValueError('ドメイン、証明書、秘密鍵、強いパスワードを確認してください。')
            if not saved and not messagebox.askyesno('外部接続を開始','自分のPCと許可されたネットワークでのみ利用します。HTTPSで外部端末から本人認証後に操作を受け付けます。開始しますか？',parent=self.root):return
        except Exception as exc:messagebox.showerror('設定を確認',str(exc),parent=self.root);return
        self.url='https://'+domain
        self.cancel=threading.Event()
        self.start_button.configure(state='disabled');self.stop_button.configure(state='normal')
        self.status.set('HTTPSサーバーを準備中…')
        auto=self.auto.get()
        config={'domain':domain,'cert':cert,'key':key,'auto':auto}
        def notify(kind,value):
            self.events.put((kind,value))
        def run():
            try:
                # Save only after the server has actually started.
                saved_once=False
                def event(kind,value):
                    nonlocal saved_once
                    if kind=='waiting' and not saved_once:
                        saved_once=True
                        if auto:
                            try:
                                keyring.set_password(SERVICE,ACCOUNT,pw)
                                CONFIG.parent.mkdir(parents=True,exist_ok=True)
                                CONFIG.write_text(json.dumps(config,ensure_ascii=False),encoding='utf-8')
                            except Exception:notify('note','自動待機設定を保存できませんでした。')
                        else:
                            try:
                                CONFIG.unlink(missing_ok=True)
                                keyring.delete_password(SERVICE,ACCOUNT)
                            except Exception:pass
                    notify(kind,value)
                asyncio.run(serve(domain,cert,key,pw,self.cancel,event))
            except Exception as exc:notify('error',f'起動失敗: {type(exc).__name__}: {exc}')
            finally:notify('finished','')
        self.worker=threading.Thread(target=run,daemon=True);self.worker.start()
    def open_site(self):
        if self.url:webbrowser.open(self.url)
    def stop(self):
        if self.cancel:self.cancel.set()
        self.stop_button.configure(state='disabled')
        self.link.configure(state='disabled')
    def close(self):
        self.closing=True;self.stop()
        if not self.worker or not self.worker.is_alive():self.root.destroy()
    def poll(self):
        try:
            while True:
                kind,value=self.events.get_nowait()
                if kind=='finished':
                    self.start_button.configure(state='normal');self.stop_button.configure(state='disabled');self.link.configure(state='disabled')
                    if not self.status.get().startswith('起動失敗'):self.status.set('停止中')
                else:
                    self.status.set(value)
                    if kind=='waiting':self.link.configure(state='normal')
        except queue.Empty:pass
        if self.closing and (not self.worker or not self.worker.is_alive()):self.root.destroy();return
        self.root.after(100,self.poll)
