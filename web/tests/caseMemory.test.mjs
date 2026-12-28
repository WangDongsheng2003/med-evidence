import assert from 'node:assert/strict'
import test from 'node:test'
import {caseTags,metadata,relatedCases,differences,editableCase} from '../src/caseMemory.js'

function sample(number,text,revision=1) {
  return {case:{number,revision,question:'模拟',unresolved:[],manifest:[]},roles:[],warnings:[],
    labs:{lines:[]},trends:[],readings:[],room:number+'-'+revision,
    evidence:[{tool:'document',text},{tool:'vision',text:'胸片'}]}
}
test('相似记录仅匹配文字标签，排除自身和旧版',()=>{
  const current=sample('A','模拟 S029。甲状腺结节 超声 2026-01-06')
  assert.deepEqual(caseTags(current),['甲状腺','结节','超声'])
  const task=(id,...texts)=>({kind:'case',id,caseNumber:id,history:texts.map((t,i)=>metadata(sample(id,t,i+1)))})
  const results=relatedCases(current,[task('A','甲状腺超声'),task('B','结节超声','胸部'),
    task('C','超声'),task('D','乳腺结节超声'),task('E','甲状腺结节超声'),{kind:'assistant'}])
  assert.deepEqual(results.map(r=>r.id),['E','D'])
  assert.deepEqual(results[1].common,['结节','超声'])
})
test('同一病例保留重复字段，显示质控与缺项变化',()=>{
  const a=sample('A',''),b=sample('A','',2)
  a.blocked=true
  a.roles=[{role:'clinical',fields:['S01','S02'].map(value=>({label:'标本号',value}))}]
  b.roles=[{role:'clinical',fields:[{label:'标本号',value:'S01'}]}]
  b.labs.lines.push({text:'模拟变化'})
  const diff=differences(a,b,{clinical:'临床科'})
  assert.deepEqual(diff.map(r=>r.label),['质控状态','临床科 · 标本号','检验对照'])
  assert.equal(diff[1].previous,'S01、S02')
  assert.throws(()=>differences(a,sample('B',''),{}))
})
test('病例版本按科室对比关联状态，证据编号仅在当前版本有效',()=>{
  const a=sample('A',''),b=sample('A','',2)
  const roles=['ultrasound','pathology']
  const names={ultrasound:'超声科',pathology:'病理科'}
  a.assessment={fusion:[{roles,label:'仅并列',refs:['E1.1']}]}
  b.assessment={fusion:[{roles,label:'仅并列',refs:['E3.1']}]}
  assert.deepEqual(differences(a,b,names),[])
  b.assessment.fusion[0].label='经取材记录关联'
  assert.deepEqual(differences(a,b,names),[{
    label:'资料关联 · 超声科 ↔ 病理科',previous:'仅并列',current:'经取材记录关联'
  }])
})
test('恢复使用新会诊凭据，原件缺失时提示补充',()=>{
  const data={...sample('A',''),snapshot:'fresh',literature:{query:'示例'}}
  const edited=editableCase(data,{sources:[{tool:'note',role:'clinical',text:'文字'},
    {tool:'previous',role:'clinical',text:'既往'}],hadImages:true})
  assert.equal(edited.previousCase.snapshot,'fresh')
  assert.equal(edited.needsFiles,true)
  assert.equal(edited.notes.clinical,'文字')
  assert.equal(edited.previousText,'既往')
  assert.equal(edited.referenceQuery,'示例')
})
