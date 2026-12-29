import test from 'node:test'
import assert from 'node:assert/strict'
import {createRealProvider, courseFields} from '../src/real.js'

const scope='site-real-1111111111111111'
function api(body,status=200) {
  return createRealProvider({base:'/api/v1',readOnly:true,course:true,scope,
    courseFetch:async url=>{
      assert.equal(new URL(url,'http://localhost').searchParams.get('data_version'),scope)
      return new Response(JSON.stringify(body),{status})
    }})
}
test('course details use only type-specific identifiers',()=>{
  for(const [type,k] of [['paper','doi'],['patent','publication_number'],['project','funder_award_id'],['award','notice_id']]){
    const fields=courseFields({type,[k]:'example',unlisted:'hidden'})
    assert(fields.some(([,value])=>value==='example'))
    assert(!JSON.stringify(fields).includes('hidden'))
  }
})
test('course reads reject changed or missing versions, including detail pages',async()=>{
  for(const version of ['another',undefined]){
    await assert.rejects(api({data_version:version,is_simulated:false}).getWork('example'),/版本/)
  }
  await assert.rejects(api({},409).getStats(),e=>e.status===409 && e.stale)
})
test('course reads reject simulation and preserve empty results',async()=>{
  await assert.rejects(api({data_version:scope,is_simulated:true}).getWork('example'),/模拟/)
  const data=await api({data_version:scope,items:[],page:1,page_size:5,total:0}).searchWorks({type:'专利',page:1,pageSize:5})
  assert.deepEqual(data.rows,[])
  assert.equal(data.total,0)
})
