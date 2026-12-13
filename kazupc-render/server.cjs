'use strict';
const http = require('node:http');
const https = require('node:https');
const { pipeline } = require('node:stream');
const upstream = new URL(process.env.KAZUPC_UPSTREAM || 'https://linkbase.freemyip.com:8443');
const original = 'https://linkbase.freemyip.com';
const publicOrigin = new URL(process.env.RENDER_EXTERNAL_URL || process.env.KAZUPC_PUBLIC_ORIGIN || 'http://localhost:10000').origin;
const token = process.env.KAZUPC_ORIGIN_TOKEN || '';
if (upstream.protocol !== 'https:' || upstream.username || upstream.password || upstream.pathname !== '/' || upstream.search || upstream.hash || !/^[a-f0-9]{64}$/.test(token)) throw new Error('Invalid origin configuration');
const START = '/kazupc/vnc.html?autoconnect=true&resize=remote&path=kazupc%2Fsocket&quality=8&compression=1&reconnect=true';
const MAX = 32*1024*1024;
const agent = new https.Agent({keepAlive:true,maxSockets:32,maxFreeSockets:8});
const common = {'X-Frame-Options':'DENY','Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'};
function pathOf(req){ const raw = (req.url || '').split('?')[0]; return /^\/kazupc\/(?:[A-Za-z0-9_.-]+\/)*[A-Za-z0-9_.-]*$/.test(raw) && !raw.split('/').some(s=>s==='.'||s==='..') ? raw : ''; }
function originOK(req){ return req.headers.origin === publicOrigin; }
function headers(req,ws=false){
  const keep = ['authorization','accept','accept-language','content-type','content-length','sec-fetch-site','x-kazupc-token','range'];
  if(ws) keep.push('sec-websocket-key','sec-websocket-version','sec-websocket-protocol','sec-websocket-extensions');
  const h={host:upstream.host,'x-kazupc-origin-token':token};
  for(const k of keep) if(req.headers[k]!==undefined) h[k]=req.headers[k];
  if (req.headers.origin === publicOrigin) h.origin=original;
  if(ws){h.connection='Upgrade';h.upgrade='websocket';}
  return h;
}
function options(req,ws=false){return {hostname:upstream.hostname,port:upstream.port||443,path:req.url,method:req.method,headers:headers(req,ws),agent:ws?false:agent,rejectUnauthorized:true,servername:upstream.hostname};}
function reply(res,code,msg,extra={}){res.writeHead(code,{...common,'Content-Type':'text/plain; charset=utf-8',...extra});res.end(msg);}
function responseHeaders(r){
  const h={}; const blocked=new Set(['connection','keep-alive','proxy-authenticate','proxy-authorization','te','trailer','transfer-encoding','upgrade','x-kazupc-origin-token','server','x-powered-by','alt-svc','set-cookie']);
  for(const k of String(r.headers.connection||'').toLowerCase().split(',')) blocked.add(k.trim());
  for(const [k,v] of Object.entries(r.headers)) if(!blocked.has(k))h[k]=v;
  if(h.location){try{const loc=new URL(h.location,original);if(loc.origin!==original||!loc.pathname.startsWith('/kazupc/'))delete h.location;else h.location=loc.pathname+loc.search+loc.hash;}catch{delete h.location;}}
  return {...h,'x-frame-options':'DENY','cache-control':'private, no-store','x-content-type-options':'nosniff','referrer-policy':'no-referrer'};
}
const server=http.createServer((req,res)=>{
  const path=(req.url||'').split('?')[0];
  if((req.method==='GET'||req.method==='HEAD')&&path==='/healthz')return reply(res,200,'Render gateway online (origin not tested)');
  if((req.method==='GET'||req.method==='HEAD')&&['/','/kazupc','/kazupc/'].includes(path))return reply(res,302,'KazuPC',{Location:START});
  const safe=pathOf(req);if(!safe||safe==='/kazupc/socket')return reply(res,404,'Not found');
  if(!['GET','HEAD','POST'].includes(req.method))return reply(res,405,'Method not allowed');
  if(req.headers.origin&&!originOK(req))return reply(res,403,'Origin refused');
  if(req.method==='POST'){
    if(safe!=='/kazupc/transfer/upload'||!originOK(req)||req.headers['sec-fetch-site']==='cross-site')return reply(res,403,'Request refused');
    const len=req.headers['content-length'];if(!/^\d+$/.test(len||'')||Number(len)>MAX||req.headers['transfer-encoding'])return reply(res,413,'Invalid file size');
  }else if(req.headers['transfer-encoding']||Number(req.headers['content-length']||0)>0)return reply(res,400,'Unexpected request body');
  const p=https.request(options(req),r=>{res.writeHead(r.statusCode,responseHeaders(r));pipeline(r,res,()=>{});});
  p.setTimeout(20000,()=>p.destroy(new Error('Origin timeout')));
  p.on('error',()=>{if(!res.headersSent)reply(res,502,'Oracle gateway is not reachable.');else res.destroy();});
  req.on('aborted',()=>p.destroy());res.on('close',()=>{if(!res.writableEnded)p.destroy();});
  req.pipe(p);
});
let active=0;
function closeWS(socket,code){if(!socket.destroyed)socket.end('HTTP/1.1 '+code+'\r\nConnection: close\r\nContent-Length: 0\r\nX-Frame-Options: DENY\r\n\r\n');}
server.on('upgrade',(req,socket,head)=>{
  if(req.method!=='GET'||pathOf(req)!=='/kazupc/socket'||!originOK(req)||String(req.headers.upgrade).toLowerCase()!=='websocket'||active>=4)return closeWS(socket,'403 Forbidden');
  active++;socket.once('close',()=>active--);socket.pause();socket.setTimeout(20000,()=>socket.destroy());
  let peer;const p=https.request(options(req,true));
  socket.on('error',()=>{p.destroy();peer?.destroy();});socket.on('close',()=>{p.destroy();peer?.destroy();});
  p.setTimeout(15000,()=>p.destroy(new Error('Origin timeout')));
  p.on('error',()=>closeWS(socket,'502 Bad Gateway'));
  p.on('response',r=>{r.resume();closeWS(socket,r.statusCode===401?'401 Unauthorized':'502 Bad Gateway');});
  p.on('upgrade',(r,s,h)=>{
    peer=s;if(socket.destroyed||r.statusCode!==101){s.destroy();return;}
    socket.setTimeout(0);s.setTimeout(0);s.on('error',()=>socket.destroy());s.on('close',()=>socket.destroy());
    let out='HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n';
    for(const name of ['sec-websocket-accept','sec-websocket-protocol','sec-websocket-extensions'])if(r.headers[name])out+=name+': '+r.headers[name]+'\r\n';
    socket.write(out+'\r\n');if(h.length)socket.write(h);if(head.length)s.write(head);socket.pipe(s);s.pipe(socket);socket.resume();
  });p.end();
});
server.requestTimeout=120000;server.headersTimeout=15000;server.maxHeadersCount=64;server.maxConnections=100;
server.listen(Number(process.env.PORT||10000),'0.0.0.0',()=>console.log('KazuPC gateway ready'));
