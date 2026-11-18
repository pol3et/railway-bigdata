import test from 'node:test';
import assert from 'node:assert/strict';
import {readdirSync,readFileSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import ts from 'typescript';

test('P6 raw-link grep: reader JSX contains no bare anchors or raw URL text',()=>{
 const failures:string[]=[];
 for(const folder of ['evidence','stream','conversation']){
  const base=fileURLToPath(new URL('../'+folder+'/',import.meta.url));
  for(const path of readdirSync(base,{recursive:true}).map(String).filter(p=>p.endsWith('.tsx')&&!/test|fixture|browser|proof|harness/.test(p))){
   const file=ts.createSourceFile(path,readFileSync(base+path,'utf8'),ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
   function walk(node:ts.Node){
    if((ts.isJsxOpeningElement(node)||ts.isJsxSelfClosingElement(node))&&node.tagName.getText(file)==='a'){
     const cls=node.attributes.properties.find(p=>ts.isJsxAttribute(p)&&p.name.getText(file)==='className');
     if(!cls?.getText(file).includes('external-chip'))failures.push(folder+'/'+path+': bare anchor');
    }
    if(ts.isJsxText(node)&&/https?:\/\/|www\./i.test(node.text))failures.push(folder+'/'+path+': raw URL literal');
    if(ts.isJsxExpression(node)&&node.expression&&ts.isPropertyAccessExpression(node.expression)&&['url','publisher_url','requested_uri','publisherUrl'].includes(node.expression.name.text)&&ts.isJsxElement(node.parent))failures.push(folder+'/'+path+': raw URL expression');
    ts.forEachChild(node,walk);
   }walk(file);
  }
 }
 assert.deepEqual(failures,[]);
});
