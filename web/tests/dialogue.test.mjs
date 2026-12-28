import test from 'node:test'
import assert from 'node:assert/strict'
import {routedSteps} from '../src/assistantPlan.js'

test('对话和文献隔离，医学追问保留证据门槛',()=>{
  assert.deepEqual(routedSteps('none','你好',{},'answer'),['chat'])
  assert.deepEqual(routedSteps('none','讲一个笑话',{},'chat'),['chat'])
  assert.deepEqual(routedSteps('none','检索超声测量相关指南',{},'chat'),['search'])
  assert.deepEqual(routedSteps('none','请查找指南并解释什么是垂直位',{},'answer'),['answer'])
  assert.throws(()=>routedSteps('none','帮我生成一份影像报告',{},'attach'),/添加/)
  assert.deepEqual(routedSteps('none','如何测量甲状腺结节',{},'attach'),['answer'])
  assert.deepEqual(routedSteps('none','甲状腺结节如何测量？',{},'chat'),['answer'])
  assert.deepEqual(routedSteps('none','那另一个呢',{},'chat',true),['answer'])
})

test('工具能力边界、禁止项与依赖优先于模型意图',()=>{
  assert.deepEqual(routedSteps('image','看看',{},'measure'),['vision'])
  assert.deepEqual(routedSteps('thyroid','帮我圈出来',{},'vision'),['segment'])
  assert.deepEqual(routedSteps('thyroid','帮我量量这个有多宽',{},'measure'),['segment','measure'])
  assert.deepEqual(routedSteps('thyroid','整理一份记录',{},'draft'),['segment','measure','draft'])
  assert.deepEqual(routedSteps('thyroid','不要分割，描述图像',{},'measure'),['vision'])
  assert.deepEqual(routedSteps('thyroid','按要求执行',{},'unknown'),['vision'])
})
