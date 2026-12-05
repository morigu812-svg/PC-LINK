# PC-LINK

iPadのSafariから、自分のWindowsまたはMacを遠隔操作するための試作版（Preview 0.2.2）です。iPadにアプリをインストールする必要はありません。操作されるPCでは専用ホストを手動で起動します。

## 起動手順

### 1. 接続サーバー
公開URL: https://pc-link-remote.onrender.com

RenderのWeb Service（Static Siteではありません）でこのリポジトリのmainを選択し、Pythonランタイム、Build Command: `pip install -r requirements-server.txt`、Start Command: `python server.py`、Health Check: `/health` を設定します。無料プランから試せます。ローカル検証はPython 3.12で以下を実行します。

```sh
python -m pip install -r requirements-server.txt
python server.py
```

### 2. PC側（専用アプリ）
[GitHub Releases](https://github.com/morigu812-svg/PC-LINK/releases) で自分のOSに合った試作版を取得してください。初回ビルドが完了するまで配布ファイルは表示されません。
- Windows 64-bit: PC-LINK-Windows-x64.exe
- Apple Silicon Mac: PC-LINK-macOS-AppleSilicon.zip
- Intel Mac: PC-LINK-macOS-Intel.zip

MacはZIPを展開します。Windows版は未署名、Mac版はアドホック署名・未公証の試作版です。組織の管理端末やセキュリティ設定に反する場合は実行しないでください。Macでは画面収録とアクセシビリティの本人による許可が必要です。アプリで「接続待機を開始」を押し、iPadで接続コードを入力し、PC側にiPadの確認番号を入力して共有を許可します。停止ボタンを押すと接続を終了します。

#### ソースから起動（Python 3.12推奨）
GitHubからZIPをダウンロードして展開し、そのフォルダーでターミナルを開きます。

Windows:
```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-host.txt
.venv\Scripts\python.exe host_gui.py
```

macOS:
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-host.txt
.venv/bin/python host_gui.py
```

公開サイトのURLは専用アプリに設定済みです。macOSでは画面収録・アクセシビリティの許可が必要です。PC側はログイン状態でホストを開いたままにします。

### 3. iPad側
Safariで公開URLを開き、PCに表示された12桁の接続コードを入力します。iPadに表示された6桁の確認番号をPC側で入力すると、そのセッションのみ許可されます。画面のタップ、右クリック、ドラッグ、スクロール、キーボード入力を試せます。

## 安全性と制限

- 所有するPCまたは明示的に許可されたPC・ネットワークでのみ使用してください。
- 接続コードは48ビットの乱数・1回限り・5分有効。PC側の手動承認は40秒以内。セッションは最大30分。
- PC側で共有停止ボタンまたはCtrl+C（CLI版）、iPad側で切断、接続喪失、iPadで別画面に移動した場合に共有を終了します。
- 画面・操作信号はWebRTCで暗号化されます。シグナリングサーバーの信頼とHTTPSが必要です。
- STUNのみを使用します。ネットワークによっては接続できません。TURN中継、無人アクセス、自動起動、音声、ファイル転送、複数モニター切替、UAC/ログイン画面の操作は未対応です。専用アプリのビルド・実機検証はGitHub Actionsの結果と利用環境に依存します。
- 画面は1台目のモニター、最大1280x720、15fps。日本語入力、Retina座標、OSごとの許可は実機で確認が必要です。
- 公開環境での本格運用前に、認証、レート制限、監査、セキュリティレビューが必要です。

## テスト
```sh
python -m pip install -r requirements-server.txt
python -m unittest discover -s tests -v
```

## 接続できないとき
Web版の「サーバー接続テスト」でHTTPSとWebSocketを確認できます。初回は無料サーバーの起動に時間がかかることがあります。HTTP/WSエラーコードを確認してください。管理されている端末やネットワークでは、管理者が許可した接続方法を利用してください。TLS検証やアクセス制限は無効にしないでください。

## 0.2.2 検証項目
承認待ち・WebRTC設定中もWebSocket受信を継続。切断時は操作を停止し、未表示の映像への入力を防止。接続中止、期限切れ、画面取得失敗、ドラッグ解放を確認する回帰テストを追加。OSの実機操作は別途必要です。
