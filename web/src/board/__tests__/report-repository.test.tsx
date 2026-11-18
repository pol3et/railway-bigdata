import { test } from 'node:test';
import assert from 'node:assert/strict';
import * as reports from '../../reports/repository';

test('report repository exposes sidebar and history with exact retry payloads',async t=>{
 const sent:Array<{url:string,method:string,body:any}>=[];
 t.mock.method(globalThis,'fetch',async(url:any,init:any)=>{
  sent.push({url:String(url),method:init.method,body:init.body?JSON.parse(init.body):undefined});
  return new Response(JSON.stringify({schema_version:1}),{status:200});
 });
 assert.equal(typeof reports.reportRepository,'function');
 const repo=reports.reportRepository();
 await repo.list({status:'trashed',limit:5,cursor:'opaque+'});
 const head={expected_head:3,client_request_id:'request'};
 await repo.rename('report',{...head,title:'Renamed'});
 await repo.trash('report',head);await repo.restoreFromTrash('report',head);
 await repo.versions('report',50);await repo.preview('report',2);
 await repo.restore('report',{...head,to_version:2,mode:'undo'});
 await repo.removeWidget('report','widget',head);
 assert.equal(sent[0].url,'/api/reports?status=trashed&limit=5&cursor=opaque%2B');
 assert.deepEqual(sent.slice(1).map(x=>[x.method,x.url]),[
  ['PATCH','/api/reports/report'],['POST','/api/reports/report/trash'],['POST','/api/reports/report/restore-from-trash'],
  ['GET','/api/reports/report/versions?limit=50'],['GET','/api/reports/report/versions/2'],
  ['POST','/api/reports/report/restore'],['POST','/api/reports/report/items/widget/remove']
 ]);
 assert.deepEqual(sent[6].body,{...head,to_version:2,mode:'undo'});
});

test('report errors preserve typed conflicts for keep-mine/use-theirs',async t=>{
 t.mock.method(globalThis,'fetch',async()=>new Response(JSON.stringify({code:'STALE_HEAD',expected_head:2,actual_head:3}),{status:409}));
 await assert.rejects(reports.request('/api/reports/r'),(e:any)=>e instanceof reports.ReportError && e.status===409 && e.code==='STALE_HEAD' && e.actualHead===3 && e.expectedHead===2);
});
