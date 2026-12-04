#!/usr/bin/env python3
"""HTMLをパスワードで暗号化し、ブラウザで復号する1枚のページにする。
AES-256-GCM、鍵は PBKDF2-HMAC-SHA256（60万回）。パスワードは環境変数 PAGE_PASSWORD。
usage: encrypt.py <in.html> <out.html>
"""
import base64, hashlib, os, sys
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ITER = 600000
src, dst = sys.argv[1], sys.argv[2]
pw = os.environ["PAGE_PASSWORD"].encode()
salt, iv = os.urandom(16), os.urandom(12)
key = hashlib.pbkdf2_hmac("sha256", pw, salt, ITER, 32)
ct = AESGCM(key).encrypt(iv, open(src, "rb").read(), None)
b = lambda x: base64.b64encode(x).decode()
page = """<!doctype html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>private</title>
<style>body{margin:0;background:#F5F7FA;font-family:-apple-system,"Hiragino Sans",sans-serif;color:#101828}
.b{max-width:380px;margin:18vh auto;background:#fff;border:1px solid #D0D5DD;border-radius:10px;padding:26px}
input,button{font-size:17px;padding:10px;width:100%;box-sizing:border-box;margin-top:10px;border-radius:6px;border:1px solid #98A2B3}
button{background:#1D4ED8;color:#fff;border:0;font-weight:700}#m{color:#B42318;font-size:14px;min-height:1.4em}</style></head><body>
<div class="b"><b>パスワードを入力</b><form id="f"><input id="p" type="password" autocomplete="current-password" autofocus>
<button>開く</button></form><p id="m"></p></div>
<script>
const S="__SALT__",I="__IV__",C="__CT__",N=__ITER__;
const d=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
async function open_(pw){
  const k0=await crypto.subtle.importKey("raw",new TextEncoder().encode(pw),"PBKDF2",false,["deriveKey"]);
  const k=await crypto.subtle.deriveKey({name:"PBKDF2",salt:d(S),iterations:N,hash:"SHA-256"},k0,{name:"AES-GCM",length:256},false,["decrypt"]);
  const pt=await crypto.subtle.decrypt({name:"AES-GCM",iv:d(I)},k,d(C));
  return new TextDecoder().decode(pt);
}
async function go(pw,quiet){
  try{const h=await open_(pw);try{localStorage.setItem("pw",pw)}catch(e){}
    document.open();document.write(h);document.close();}
  catch(e){if(!quiet)document.getElementById("m").textContent="パスワードが違う";try{localStorage.removeItem("pw")}catch(e){}}
}
document.getElementById("f").addEventListener("submit",e=>{e.preventDefault();document.getElementById("m").textContent="";go(document.getElementById("p").value,false)});
(function(){let k=null;
  try{const m=/^#k=(.+)$/.exec(location.hash);if(m){k=decodeURIComponent(m[1]);history.replaceState(null,"",location.pathname+location.search)}}catch(e){}
  if(k){go(k,true);return}
  try{const s=localStorage.getItem("pw");if(s)go(s,true)}catch(e){}})();
</script></body></html>"""
page = page.replace("__SALT__", b(salt)).replace("__IV__", b(iv)).replace("__CT__", b(ct)).replace("__ITER__", str(ITER))
os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
open(dst, "w", encoding="utf-8").write(page)
print("ENCRYPTED", len(page))
