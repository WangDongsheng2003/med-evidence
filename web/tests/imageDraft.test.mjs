import test from 'node:test'
import assert from 'node:assert/strict'
import { draftInputs, localRecord, reportText, verifyPassage } from '../src/imageDraft.js'
import { describeRegion } from '../src/imageTools.js'

const geometry = {
  area:288, lines:[{length:24},{length:12}], perimeter:72,
  components:2, touchesEdge:true, center:{x:44,y:45},
  features:{height_width_ratio:0.5, gray:{mean:48.122}, bright:{count:0,points:[]}},
}
const run = {steps:['reuse','measure','features'], scale:null, selected:true, edits:2, mask:'导入掩膜'}

test('草稿仅发送运行过的工具数据，不附带掩膜、图片、检索词或坐标', () => {
  const data = draftInputs(geometry,{...run,search:{question:'private'}})
  assert.deepEqual(data,{
    components:2, selected:true, touches_edge:true,
    measurement:{area:288, long:24, short:12, unit:'px'},
    features:{ratio:0.5, mean:48.1, bright:0},
  })
  assert.equal(draftInputs(geometry,{...run,steps:['search']}),null)
  assert.equal(draftInputs({...geometry,issue:'empty'},run),null)
  assert.equal(draftInputs(null,run),null)
})

test('标定按长度和面积分别换算，未筛查不能写成零', () => {
  const scaled = draftInputs(geometry,{...run,scale:0.2,steps:['measure']})
  assert.deepEqual(scaled.measurement,{unit:'mm',long:4.8,short:2.4,area:11.52})
  assert.equal(scaled.features,null)
  const tiny = draftInputs({...geometry,lines:null,features:{...geometry.features,bright:null}},run)
  assert.equal(tiny.measurement.long,null)
  assert.equal(tiny.features.bright,null)
  assert.equal(draftInputs(geometry,{...run, steps:['features']}).measurement,null)
})

test('人工改写保留原始读数和复核提示，只有选中的原文会附上', () => {
  const region = describeRegion(geometry,null,run.steps,true)
  const record = localRecord(run,region,draftInputs(geometry,run))
  const draft = {description:'模型段落',origin:'本地模型',review:'核对边缘'}
  const hit = {snippet:'原文开头',page:3,evidence_id:'example',sources:['private.pdf']}
  const quote = {...hit,text:'原文开头及正文'}
  for (const change of [{page:4},{evidence_id:'old'},{text:'已更新'}]) {
    assert.throws(() => verifyPassage(hit,{...quote,...change}))
  }
  const ref = verifyPassage(hit,quote)
  assert.doesNotMatch(reportText(record,draft,draft.description,'',[]),/背景参考|人工备注|原文开头/)
  const text = reportText(record,draft,'新描述','复查',[ref])
  assert.match(text,/288 px²/)
  assert.match(text,/人工编辑/)
  assert.match(text,/触及边缘/)
  assert.match(text,/原文开头及正文/)
  assert.doesNotMatch(text,/private|模型段落|mm²/)
})
