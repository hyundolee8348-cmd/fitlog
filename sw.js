const CACHE='fitlog-2ef06e6f';
const LOCAL=['./','manifest.webmanifest','icon-180.png','icon-192.png','icon-512.png'];
const LIB='https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/';
self.addEventListener('install',e=>e.waitUntil((async()=>{
  const c=await caches.open(CACHE);
  await c.addAll(LOCAL);
  await Promise.all(['leaflet.min.js','leaflet.min.css'].map(f=>fetch(LIB+f,{mode:'no-cors'}).then(r=>c.put(LIB+f,r)).catch(()=>{})));
  await self.skipWaiting();
})()));
self.addEventListener('activate',e=>e.waitUntil((async()=>{
  for(const k of await caches.keys())if(k.startsWith('fitlog-')&&k!==CACHE)await caches.delete(k);
  await self.clients.claim();
})()));
// 앱 파일은 네트워크 우선(업데이트 반영), 오프라인이면 저장본. 지도 타일은 저장하지 않는다.
self.addEventListener('fetch',e=>{
  const q=e.request,u=new URL(q.url);
  if(q.method!=='GET')return;
  if(q.url.startsWith(LIB)){e.respondWith(caches.match(q.url).then(r=>r||fetch(q)));return}
  if(u.origin!==location.origin)return;
  e.respondWith((async()=>{
    const c=await caches.open(CACHE);
    try{
      const r=await fetch(q);
      if(r.ok&&!r.redirected)c.put(q,r.clone());
      return r;
    }catch(err){
      return (await c.match(q,{ignoreSearch:true}))||(q.mode==='navigate'&&await c.match('./'))||Response.error();
    }
  })());
});
