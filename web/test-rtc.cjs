const assert=require('node:assert/strict');
const fs=require('node:fs'),vm=require('node:vm');
const source=fs.readFileSync(__dirname+'/rtc.js','utf8');
class Peer {
 constructor() {this.connectionState='new';this.remoteDescription=null;this.channel={readyState:'open',messages:[],close(){this.readyState='closed';},send(x){this.messages.push(JSON.parse(x));}};}
 addTrack(){return {getParameters:()=>({encodings:[{}]}),setParameters:async()=>{}};}
 createDataChannel(){return this.channel;}
 async createOffer(){return {type:'offer',sdp:'v=0\r\na=fingerprint:sha-256 AA\r\n'};}
 async setLocalDescription(value){this.localDescription=value;}
 async setRemoteDescription(value){this.remoteDescription=value;}
 async addIceCandidate(value){this.candidate=value;}
 close(){this.connectionState='closed';}
}
const tick=async()=>{await new Promise(setImmediate);await new Promise(setImmediate);};
function fixture() {
 const calls=[],labels=[],timers=[];let events=[];
 const request=async(path,body)=>{
  calls.push({path,body});
  if(path==='rtc/events'){const signals=events;events=[];return {signals};}
  if(path==='rtc/input')return {id:body.id,status:200};
  return {};
 };
 const context=vm.createContext({console,crypto:require('node:crypto').webcrypto,Uint8Array,RTCPeerConnection:Peer,
  setTimeout:fn=>{timers.push(fn);return timers.length;},clearTimeout(){}});
 vm.runInContext(source,context);
 context.request=request;context.label=x=>labels.push(x);
 context.current={key:'share-key',stream:{getVideoTracks:()=>[{getSettings:()=>({width:1920,height:1080})}]}};
 const rtc=vm.runInContext('new RelayRtc(current,request,label)',context);
 return {rtc,calls,labels,timers,setEvents:value=>events=value};
}
(async()=>{
 {
  const f=fixture();await f.rtc.start();await tick();
  assert.equal(f.calls[0].body.signal.type,'offer');
  assert.equal(f.rtc.direct,false);
  f.setEvents([{generation:f.rtc.generation,type:'candidate',body:{candidate:'candidate:test'}},
    {generation:f.rtc.generation,type:'answer',body:{type:'answer',sdp:'test'}},
    {generation:f.rtc.generation,type:'ready',body:{}}]);
  await f.rtc.poll();
  assert.equal(f.rtc.direct,true);assert.equal(f.rtc.pc.candidate.candidate,'candidate:test');
  assert.equal(f.rtc.channel.messages[0].type,'active');
  f.rtc.control(JSON.stringify({id:1,input:{key:'grant',actions:[]}}));await tick();
  assert.equal(f.calls.filter(x=>x.path==='rtc/input').length,1);
  assert.equal(f.rtc.channel.messages.at(-1).id,1);
  f.rtc.fallback();await tick();assert.equal(f.rtc.direct,false);assert.equal(f.rtc.closed,true);
  assert(f.calls.some(x=>x.path==='rtc/active'&&x.body.active===false));
  assert.equal(f.labels.at(-1),'Relay connection');
  const before=f.calls.filter(x=>x.path==='rtc/input').length;
  f.rtc.control(JSON.stringify({id:1,input:{}}));await tick();
  assert.equal(f.calls.filter(x=>x.path==='rtc/input').length,before,'Never replay input after fallback');
 }
 {
  const f=fixture();await f.rtc.start();await tick();
  f.timers[0]();await tick();assert.equal(f.rtc.closed,true,'ICE timeout must preserve relay');
 }
 {
  const f=fixture();await f.rtc.start();await tick();
  f.setEvents([{generation:'stale',type:'ready',body:{}}]);await f.rtc.poll();
  assert.equal(f.rtc.direct,false,'Ignore signals from old attempts');
  f.rtc.close();assert.equal(f.rtc.pc.connectionState,'closed');
 }
 console.log('PASS: RTC offer/answer, queued ICE, readiness, direct input, timeout, fallback, stale signaling and no replay');
})().catch(error=>{console.error(error);process.exitCode=1;});
