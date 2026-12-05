# PC-LINK

自分の Windows / Mac を iPad の Safari などから操作する個人用リモートデスクトップ（Preview 0.3.2）。

公開URL: https://pc-link-remote.onrender.com

## 初回設定

1. [Render の PC-LINK Web Service](https://dashboard.render.com/web/srv-dc9q04bm8hqs739aqqi0) の Environment に、環境変数 `PC_LINK_PASSWORD` を設定してください。パスワードマネージャーで生成した20〜128文字の強い半角パスワードを使います。GitHubやソースコードに書かないでください。未設定時は遠隔操作を拒否します。
2. [Releases](https://github.com/morigu812-svg/PC-LINK/releases) から Preview 0.3 の自分のPC向けアプリを取得します。初回だけ本人用パスワードを入力し、「保存して自動待機を開始」を押します。以後はOSの資格情報ストアから読み出し、アプリ起動時に自動待機します。
3. iPadで公開URLを開き、同じ本人用パスワードで初回認証します。認証状態はHttpOnly/SameSite Cookieに30日保存されます。以後はサイトを開くだけで接続します。

接続コードやPC側の毎回の承認番号は不要です。PC側アプリの起動自体が共有待機の許可となります。アプリが停止中・未起動のときは共有できません。アプリを閉じるか停止ボタンを押すと、待機と共有が終了します。切断後はアプリが開いている場合だけ再び待機します。OSの自動起動や隠れた常駐は行いません。PCが起動しログインしている必要があります。

## 安全性・制限

本人所有または明示的な許可を得た端末とネットワークでのみ使用してください。認証済みブラウザからはPC側の都度承認なしで操作できるため、PCおよびiPadを保護してください。端末紛失時はRenderのパスワードを変更して再デプロイしてください。Cookie失効の記録はメモリ上のため再起動時には失われます。PC側の認証情報はWindows資格情報マネージャーまたはMacキーチェーンを利用します。OS側の保存失敗時は再起動後に再入力が必要です。

映像・操作はWebRTC暗号化通信。STUNのみのため、端末間で通信できないネットワークでは接続できません。TURNなし。WindowsのUAC・ログイン画面、Macの画面収録／アクセシビリティ権限、音声、複数ディスプレイには制限があります。PCをスリープさせない状態で利用してください。無署名／未公証の試作版です。実機検証は必要です。

## 開発・テスト

Python 3.12推奨。サーバー: pip install -r requirements-server.txt / python server.py。起動前にPC_LINK_PASSWORDを設定してください。

PC: pip install -r requirements-host.txt / python host_gui.py。

サーバーテスト: python -m unittest discover -s tests -v

Windows / macOSテスト: python -m unittest discover -s tests_host -v

自動ビルドはGitHub Actions。Renderはmainの更新を検知し、サーバーテストを実行します。

## 0.3.1
古いアプリへの更新案内、初回設定と認証Cookieの確認、接続状態の再確認、映像停止中の入力停止、Windows/Macホストのタイムアウトとエラー処理、再接続の競合を修正。専用アプリの実機検証は別途必要です。

## 0.3.2 — 接続管理方式の選択
Web画面でWebSocket（既定）またはHTTPSポーリングを選べます。選択はブラウザに保存します。PC側は従来のWebSocketホストのままです。本人認証、同時接続数制限、切断時の共有停止は共通で、HTTPS側には30秒の受信期限があります。これは接続管理のみの代替方式で、映像と操作は引き続きWebRTCです。ネットワークの利用規則に従い、許可された環境で使用してください。WebRTCが使えない環境での接続を保証するものではありません。
