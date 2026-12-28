import test from 'node:test'
import assert from 'node:assert/strict'
import {planTask,tools,orderSteps,routedSteps} from '../src/assistantPlan.js'
import {defaults,requestedIndex,studyActions} from '../src/studies.js'

test('序列入口只允许查看、检索和检查，不提供甲状腺专用操作',()=>{
  assert.deepEqual(planTask('study','检查影像质量和层间距'),['inspect','series','quality'])
  assert.deepEqual(planTask('study','预览第 2 层'),['inspect','series','slice'])
  assert.deepEqual(planTask('study','多层对照'),['inspect','series','montage'])
  assert.deepEqual(routedSteps('study','浏览一下',{},'montage'),['inspect','series','montage'])
  assert.deepEqual(planTask('study','描述当前切片'),['vision'])
  assert.throws(()=>planTask('study','进行分割'),/选择单层并框选目标/)
  assert.throws(()=>orderSteps('study',['draft']))
  assert.throws(()=>orderSteps('image',['slice']))
  for (const [id,tool] of Object.entries(tools)) {
    for(const kind of tool.kinds) {
      if(tool.mdt) assert.throws(()=>orderSteps(kind,[id]),/不支持/)
      else assert.equal(orderSteps(kind,[id]).at(-1),id)
    }
  }
})

test('选择的层号按一开始计数，错误层号拒绝而非替换',()=>{
  const series=[{count:11,center:40,width_window:300,spacing:[.5,.5,null],warnings:[]}]
  const study={series,...defaults(series,0)}
  assert.equal(study.index,5)
  assert.equal(requestedIndex('第 1 层',study),0)
  assert.equal(requestedIndex('第11帧',study),10)
  assert.throws(()=>requestedIndex('第12层',study))
  assert.throws(()=>requestedIndex('第0层',study))
  assert.match(studyActions(study,'检查质量').quality().message,/未知/)
})
