# PC-LINK

iPadのSafariから、自分のWindowsまたはMacを遠隔操作するための試作版（Preview 0.1）です。iPadにアプリをインストールする必要はありません。操作されるPCでは専用ホストを手動で起動します。

## 起動手順

### 1. 接続サーバー
RenderのWeb Service（Static Siteではありません）でこのリポジトリのmainを選択し、Pythonランタイム、Build Command: `pip install -r requirements-server.txt`、Start Command: `python server.py`、Health Check: `/health` を設定します。無料プランから試せます。ローカル検証はPython 3.12で以下を実行します。

```sh
python -m pip install -r requirements-server.txt
python server.py
```

### 2. PC側（Python 3.12推奨）
GitHubからZIPをダウンロードして展開し、そのフォルダーでターミナルを開きます。

Windows:
```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-host.txt
.venv\Scripts\python.exe host.py
```

macOS:
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-host.txt
.venv/bin/python host.py
```

サイトのHTTPS URLを入力します。macOSでは画面収録・アクセシビリティの許可が必要です。PC側はログイン状態でホストを開いたままにします。

### 3. iPad側
Safariで公開URLを開き、PCに表示された12桁の接続コードを入力します。iPadに表示された6桁の確認番号をPC側で入力すると、そのセッションのみ許可されます。画面のタップ、右クリック、ドラッグ、スクロール、キーボード入力を試せます。

## 安全性と制限

- 所有するPCまたは明示的に許可されたPC・ネットワークでのみ使用してください。
- 接続コードは48ビットの乱数・1回限り・5分有効。PC側の手動承認は40秒以内。セッションは最大30分。
- PC側でCtrl+C、iPad側で切断、接続喪失、iPadで別画面に移動した場合に共有を終了します。
- 画面・操作信号はWebRTCで暗号化されます。シグナリングサーバーの信頼とHTTPSが必要です。
- STUNのみを使用します。ネットワークによっては接続できません。TURN中継、無人アクセス、自動起動、音声、ファイル転送、複数モニター切替、UAC/ログイン画面の操作、実行ファイルの配布は未対応です。
- 画面は1台目のモニター、最大1280x720、15fps。日本語入力、Retina座標、OSごとの許可は実機で確認が必要です。
- 公開環境での本格運用前に、認証、レート制限、監査、セキュリティレビューが必要です。

## テスト
```sh
python -m pip install -r requirements-server.txt
python -m unittest discover -s tests -v
```
