import assert from 'node:assert/strict'
import test from 'node:test'
import {blockMode,blockQuality} from '../src/histology.js'
import {suggestedTerms,imageChoices} from '../src/agentFlow.js'
import {imagingIntent} from '../src/mdt.js'

test('染色不明时必须单独确认图块质控，不能授权病理特征推理',()=>{
  const tile=value=>({width:400,height:400,rgb:Buffer.alloc(224*224*3,value).toString('base64')})
  const blocks={width:400,height:400,tiles:[tile(255),tile(0)],separate:true}
  assert.equal(blockMode(blocks),'')
  assert.equal(blockMode({...blocks,qualityOnly:true}),'quality')
  assert.equal(blockMode({...blocks,qualityOnly:true,confirmed:true}),'')
  assert.equal(blockMode({...blocks,confirmed:true}),'fields')
  assert.equal(blockMode({...blocks,qualityOnly:true,separate:false}),'')
  const text=blockQuality(blocks)
  assert.match(text,/未运行 H&E/)
  assert.match(text,/近白 100.0%/)
  assert.match(text,/近黑 100.0%/)
  assert.match(text,/亮度恒定/)
  assert.throws(()=>blockQuality({...blocks,tiles:[tile(1),tile(1)]}),/不同/)
})

test('按实际测量工具生成检索词，保留用户的明确限制',()=>{
  const terms=q=>suggestedTerms(q,['ultrasound','pathology'],true,'thyroid',true)
  assert.equal(terms('分析甲状腺超声和病理图块，结合指南生成综合报告'),'甲状腺 超声 测量')
  assert.match(terms('查病理指南'),/病理/)
  assert.equal(terms('分析超声和病理，跳过文献'),'')
  const choices=imageChoices({question:'染色方式未知，分析一下',entries:[{role:'pathology',width:900,height:600}]})
  assert.deepEqual(choices,['vision'])
  const modes=['anatomy','lung','both']
  assert.equal(imagingIntent('胸部 CT 既要检出肺结节，也要分割解剖结构',modes),'both')
  assert.equal(imagingIntent('肺部 CT 只做结构分割，不检测肺结节',modes),'anatomy')
})
