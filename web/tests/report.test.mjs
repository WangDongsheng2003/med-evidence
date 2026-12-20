import test from 'node:test'
import assert from 'node:assert/strict'
import { eligible, reportCSV } from '../src/report.js'

test('comparison choices need a known common side and dimensions', () => {
  const a = {site:'右叶',maximum_mm:5}
  assert.ok(eligible(a,{site:'右侧叶',maximum_mm:8}))
  for(const site of ['', '左叶', '峡部']) assert.ok(!eligible(a,{site,maximum_mm:5}))
  assert.ok(!eligible(a,{...a,maximum_mm:null}))
})

test('CSV quotes text, neutralizes spreadsheet formulas and keeps signed changes numeric', () => {
  const row = {id:1, line:1, site:'左叶', level:'上极', dimensions_mm:[5,4], maximum_mm:5,
    warnings:[], quote:'=A1,"example"'}
  const csv = reportCSV({
    current:{rows:[row],checks:[{id:1,missing:['回声']}]},
    previous:{rows:[{...row,quote:'旧记录'}]},
    comparisons:[{current:1,previous:1,delta_mm:-2}],
  })
  assert.ok(csv.startsWith('\uFEFF'))
  assert.equal(csv.split('\r\n').length,3)
  assert.ok(csv.includes('"回声"'))
  assert.ok(csv.includes(`"1","-2","'=A1,""example"""`))
})
