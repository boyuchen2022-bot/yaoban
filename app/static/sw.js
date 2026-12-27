const CACHE='yaoban-static-v1';
const assets=['/', ...['index.html','app.css','chat.css','main.js','chat.js','forms.js','icon-192.png','icon-512.png','hero.svg','bottle.svg','tablet.svg','pill.svg','mark.svg','manifest.webmanifest'].map(file=>'/static/'+file)];
self.addEventListener('install',e=>e.waitUntil(caches.open(CACHE).then(c=>c.addAll(assets)).then(()=>self.skipWaiting())));
self.addEventListener('activate',e=>e.waitUntil(caches.keys().then(keys=>Promise.all(keys.filter(k=>k.startsWith('yaoban-static-')&&k!==CACHE).map(k=>caches.delete(k)))).then(()=>self.clients.claim())));
self.addEventListener('fetch',e=>{
 const url=new URL(e.request.url);
 if(e.request.method!=='GET'||url.origin!==self.location.origin||!assets.includes(url.pathname))return;
 e.respondWith(fetch(e.request).then(async r=>{
   if(r.ok){const c=await caches.open(CACHE);await c.put(url.pathname,r.clone())}
   return r;
 }).catch(()=>caches.match(url.pathname)));
});
