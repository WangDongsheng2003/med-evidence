import test from 'node:test'
import assert from 'node:assert/strict'
import {routeMessage,nextTasks} from '../src/routeImage.js'
import {planTask} from '../src/assistantPlan.js'

test('识别请求不会直接运行甲状腺专用分割',()=>{
  assert.deepEqual(planTask('image','这张图是不是超声？'),['route'])
  assert.deepEqual(planTask('study','识别模态和视图'),['route'])
  assert.throws(()=>planTask('image','识别模态并测量大小'))
  assert.deepEqual(planTask('thyroid','测量大小'),['segment','measure'])
})

test('按工具状态和用户确认的影像类型提供建议',()=>{
  const available=['box','box_measure','box_draft','search','vision']
  const [suggestion]=nextTasks('image',available,1,'ultrasound',true)
  assert.deepEqual(planTask('image',suggestion,{roi:{}}),['box','box_measure','search','box_draft'])
  assert.ok(!suggestion.includes('甲状腺'))
  assert.deepEqual(nextTasks('image',available,1,'document',true),['描述图中明暗分布'])
  assert.deepEqual(nextTasks('image',available,1,'ct',false),['描述图中明暗分布'])
  assert.deepEqual(planTask('image',nextTasks('image',['box_draft'],1,'mri',true)[0],{roi:{}}),
    ['box','box_measure','box_draft'])
  assert.deepEqual(nextTasks('image',['measure','vision'],1,'ultrasound'),['描述图中明暗分布'])
  assert.deepEqual(nextTasks('thyroid',['measure'],1,'ultrasound'),['测量大小'])
  assert.deepEqual(nextTasks('thyroid',['measure'],1,'ct'),[])
  assert.deepEqual(nextTasks('study',['quality','montage'],1,'ct'),['检查影像质量和层间距'])
})

test('显示来源、缺失文件和模型相对分数',()=>{
  assert.match(routeMessage({axes:{},note:'待补齐模型文件'}),/暂无可用/)
  assert.match(routeMessage({axes:{modality:{code:'ct',label:'CT',source:'metadata'}}}),/DICOM 字段/)
  const message=routeMessage({axes:{modality:{code:'ultrasound',label:'超声',source:'biomedclip_zero_shot',score:.78}}})
  assert.match(message,/0.78/)
  assert.match(message,/核对原图/)
})
