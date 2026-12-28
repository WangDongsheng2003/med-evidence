"""Synthetic volumes only. No model files or cloud service are needed."""
import base64
from pathlib import Path
from threading import Event
import unittest
from unittest.mock import patch

try:
    import nibabel as nib
    import numpy as np
    from med_evidence import assistant, mdt, radiology as rad, volumes
except ImportError:
    rad = None


@unittest.skipIf(rad is None,"requires API dependencies")
class Radiology(unittest.TestCase):
    def setUp(self):
        self.token = "f"*48
        self.plan = rad.Plan(confirmed=True,mode="lung",token=self.token)
        image = np.full((64,64,32),-950,dtype=np.int16)
        image[10:45,15:50,8:28] = 35
        nii = nib.Nifti1Image(image,np.diag([-.703125,.703125,-1.25,1]))
        nii.header.set_xyzt_units("mm")
        self.stack, = volumes.nifti(nii.to_bytes())

    def test_scope_and_consent(self):
        basic = dict(question="测试",team=["radiology","qc"],sources=[])
        with self.assertRaises(ValueError):
            mdt.Consultation(**basic)
        with self.assertRaises(ValueError):
            mdt.Consultation(question="测试",team=["clinical","qc"],sources=[],imaging=self.plan)
        with self.assertRaises(ValueError):
            mdt.Consultation(**{**basic,"sources":[dict(role="radiology",tool="lung",text="伪造")]})
        for extra in [dict(confirmed=False),dict(mode="other"),dict(resolution=2),
                      dict(image={"width":65,"height":65,"rgb":"AAAA"}),dict(filename="path")]:
            with self.assertRaises(ValueError):
                rad.Plan(**{**self.plan.model_dump(),**extra})
        with self.assertRaises(ValueError):
            assistant.Decision(question="肺结节",kind="study",approved=["lung"])

    def test_mr_requires_own_profile_and_does_not_apply_ct_window(self):
        with self.assertRaises(ValueError):
            rad.Plan(mode="mri",confirmed=True,token=self.token,resolution=6)
        plan=rad.Plan(mode="mri",confirmed=True,token=self.token,resolution=3)
        self.stack.modality="MR"
        self.stack.pixels=self.stack.pixels+1000
        sessions={self.token:[self.stack]}
        self.assertIs(rad.resolve(plan,sessions),self.stack)
        self.assertTrue(rad.canonical(self.stack,"mri",3)[0].min()>=0)
        with self.assertRaises(rad.Problem):
            rad.resolve(self.plan,sessions)
        self.stack.modality="CT"
        with self.assertRaises(rad.Problem):
            rad.resolve(plan,sessions)

    def test_prior_study_paired_only_under_matching_confirmations(self):
        now=rad.Plan(mode="anatomy",confirmed=True,token=self.token,resolution=3)
        old=now.model_copy(update={"token":"a"*48})
        basic=dict(question="两期对照",team=["radiology","qc"],sources=[],imaging=now)
        for other in (now,old.model_copy(update={"resolution":6}),old.model_copy(update={"allow_coarser":True}),
                      old.model_copy(update={"mode":"mri"})):
            with self.assertRaises(ValueError):
                mdt.Consultation(**basic,previous_imaging=other)
        body=mdt.Consultation(**basic,previous_imaging=old)
        with patch.object(rad,"run",side_effect=[dict(text="A",items=[],values={"测试":v},resolution=3)
                                                 for v in (8,5)]) as run:
            result=mdt.conference(body,lambda _:None,Event(),None,self.stack,previous_stack=self.stack)
        self.assertEqual(run.call_count,2)
        self.assertEqual(result["trends"][0]["refs"],["E2.1","E1.1"])
        self.assertIn("差值 +3.000",result["report"])
        self.assertTrue(result["readings"][1]["prior"])
        self.assertNotIn(old.token,str(result))

    def test_pair_must_not_ignore_conflicting_dicom_metadata(self):
        from dataclasses import replace
        for key,a,b in (("BodyPartExamined","CHEST","ABDOMEN"),("ViewPosition","AP","PA")):
            with self.assertRaises(rad.Problem):
                rad.check_pair(replace(self.stack,routing_tags={key:a}),replace(self.stack,routing_tags={key:b}))

    def test_one_retry_changes_only_anatomy_grid_with_explicit_permission(self):
        plan = rad.Plan(mode="both",confirmed=True,token=self.token,resolution=3,allow_coarser=True)
        calls,failed = [],[]
        def run(tool,current,*args):
            calls.append((tool,current.resolution,current.allow_coarser))
            if tool=="anatomy" and current.resolution==3:
                raise rad.GridTooLarge("网格过大")
            return dict(text="模拟结果")
        with patch.object(assistant,"schedule",return_value=["anatomy","lung"]),patch.object(rad,"run",side_effect=run):
            values = rad.consult(plan,self.stack,"检查",Event(),lambda _:None,on_failure=lambda *e:failed.append(e))
        self.assertEqual(calls,[("anatomy",3,True),("anatomy",6,False),("lung",3,True)])
        self.assertEqual(failed,[])
        self.assertEqual(plan.resolution,3)
        self.assertIn("改用 6 mm",values[0]["via"])
        self.assertTrue(values[0]["retried"])
        self.assertNotIn("retried",values[1])
        for mode,grid in [("lung",3),("anatomy",6)]:
            with self.assertRaises(ValueError):
                rad.Plan(mode=mode,confirmed=True,token=self.token,resolution=grid,allow_coarser=True)

    def test_failure_keeps_other_ct_result_without_unapproved_retry(self):
        for consent,problem,attempts in [(False,rad.GridTooLarge,1),(True,rad.Problem,1),(True,rad.GridTooLarge,2)]:
            failed = []
            plan = rad.Plan(mode="both",confirmed=True,token=self.token,resolution=3,allow_coarser=consent)
            with patch.object(assistant,"schedule",return_value=["anatomy","lung"]),patch.object(
                    rad,"run",side_effect=[problem("未完成")]*attempts+[dict(text="模拟结果")]) as run:
                values = rad.consult(plan,self.stack,"检查",Event(),lambda _:None,on_failure=lambda *e:failed.append(e))
            self.assertEqual(run.call_count,attempts+1)
            self.assertEqual([r["tool"] for r in values],["lung"])
            self.assertEqual([item[0] for item in failed],["anatomy"])

    def test_stop_cancels_grid_retry(self):
        plan = rad.Plan(mode="anatomy",confirmed=True,token=self.token,resolution=3,allow_coarser=True)
        stopped = Event()
        def emit(event):
            if "改用" in event["stage"]:
                stopped.set()
        with patch.object(rad,"run",side_effect=rad.GridTooLarge("超限")) as run,self.assertRaises(InterruptedError):
            rad.consult(plan,self.stack,"检查",stopped,emit)
        self.assertEqual(run.call_count,1)

    def test_ticket_and_modality(self):
        with self.assertRaises(rad.Problem):
            rad.resolve(self.plan,{})
        group = {self.token:[self.stack]}
        self.assertIs(rad.resolve(self.plan,group),self.stack)
        for modality in ("MR","DX","US"):
            self.stack.modality = modality
            with self.assertRaises(rad.Problem):
                rad.resolve(self.plan,group)
        self.stack.modality = "CT"
        self.stack.routing_tags={"BodyPartExamined":"HEAD"}
        with self.assertRaises(rad.Problem):
            rad.resolve(self.plan,group)
        self.stack.routing_tags={}
        self.stack.axes=None
        with self.assertRaises(rad.Problem):
            rad.resolve(self.plan,group)

    def test_reverse_axes_and_boxes(self):
        grid = rad.canonical(self.stack,"lung",6)
        vol,shape,spacing,inverse = grid
        self.assertEqual(shape,(64,64,32))
        np.testing.assert_allclose(spacing,[.703125,.703125,1.25])
        self.assertEqual(vol[0,0,0],self.stack.pixels[-1,0,-1])
        result=rad.summarise("lung",dict(count=1,scores=[.52],boxes=[[4,3,0,6,7,4]]),None,grid,6)
        self.assertIn("第 30 层，第 6 行，第 59 列",result["text"])
        self.assertTrue(base64.b64decode(result["preview"]).startswith(b"\x89PNG"))
        result=rad.summarise("lung",dict(count=0,scores=[],boxes=[]),None,grid,6)
        self.assertIn("不代表排除",result["text"])
        self.assertNotIn("preview",result)

    def test_nonfinite_and_too_large(self):
        self.stack.spacing[1] = 100
        with self.assertRaises(rad.Problem):
            rad.canonical(self.stack,"lung",6)
        self.stack.pixels[0,0,0] = np.nan
        with self.assertRaises(rad.Problem):
            rad.canonical(self.stack,"anatomy",6)

    def test_swapped_axes_resampled_coordinates(self):
        # Original XYZ grid becomes YZX with an X flip after RAS reorientation.
        self.stack.axes=np.array([[0,-1,0],[0,0,1],[1,0,0]],dtype=float)
        self.stack.spacing=[1.40625,2.5,1.40625]
        grid=rad.canonical(self.stack,"lung",6)
        self.assertEqual(grid[1],(127,63,127))
        data=dict(count=1,scores=[.64],boxes=[[8,18,38,12,22,42]])
        result=rad.summarise("lung",data,None,grid,6)
        self.assertIn("第 11 层，第 59 行，第 21 列",result["text"])

    def test_wrong_grid_rejected_before_measuring(self):
        self.assertEqual(len(rad.ANATOMY),118)
        self.assertEqual(rad.ANATOMY[51],"心脏")
        self.assertEqual(rad.ANATOMY[104],"右第1肋")
        with patch.object(np,"load",return_value=np.zeros((1,1,1),np.uint8)):
            with patch.object(rad,"assets",return_value=[None,None,(Path("labels.json"),"")]), \
                    patch.object(Path,"read_text",return_value='{"labels":{"background":0}}'):
                with self.assertRaises(ValueError):
                    rad.summarise("anatomy",{"classes":1},Path("."),rad.canonical(self.stack,"anatomy",6),6)

    def test_cxr_full_frame_and_scores(self):
        image=dict(width=80,height=80,rgb=base64.b64encode(bytes(range(240))*80).decode())
        plan=rad.Plan(mode="cxr",confirmed=True,image=image)
        self.assertEqual(rad.radiograph(plan,None).shape,(80,80))
        with patch.object(rad,"status",return_value=""),patch.object(rad,"invoke",return_value={"scores":[.3]*18}):
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as tmp,patch.object(rad.routing,"LOCAL",Path(tmp)):
                result=rad.run("cxr",plan,None,Event())
                self.assertTrue(base64.b64decode(result["preview"]).startswith(b"\x89PNG"))
        image["rgb"]="AAAA"
        with self.assertRaises(rad.Problem):
            rad.radiograph(rad.Plan(mode="cxr",confirmed=True,image=image),None)
        result=rad.summarise("cxr",dict(scores=[.04]*17+[.8]),None,None,6)
        self.assertEqual(len(result["items"]),18)
        with self.assertRaises(ValueError):
            rad.summarise("cxr",dict(scores=[float("nan")]*18),None,None,6)

    def test_independent_role_calls_tools_once_and_preserves_refs(self):
        params = self.plan.model_copy(update={"mode":"both"})
        body=mdt.Consultation(question="核对 CT",team=list(mdt.DEPARTMENTS),sources=[],imaging=params)
        calls = [assistant._call("anatomy",0),assistant._call("lung",1)]
        packet = dict(choices=[dict(finish_reason="tool_calls",message=dict(tool_calls=calls))])
        with patch.object(assistant.vision,"_exchange",return_value=packet),patch.object(
                rad,"run",side_effect=lambda tool,*args:dict(text="模拟"+tool,items=[])) as run:
            result = mdt.conference(body,lambda _:None,Event(),None,self.stack)
        self.assertEqual([call.args[0] for call in run.call_args_list],["anatomy","lung"])
        self.assertEqual([r["ref"] for r in result["readings"]],["E1.1","E2.1"])
        self.assertEqual([r["via"] for r in result["readings"]],["模型调度"]*2)
        self.assertEqual(len(result["deliveries"]),20)
        self.assertNotIn(self.token,str(result))
        self.assertIn("模拟lung",result["report"])
        self.assertEqual(sum(r["status"]=="missing" for r in result["roles"]),3)

    def test_validate_entire_batch_before_dispatch(self):
        first = assistant._call("anatomy",0)
        second = assistant._call("lung",1)
        wrong = assistant._call("lung",1)
        wrong["function"]["arguments"]='{"path":"ignored"}'
        for last in (first,wrong,assistant._call("cxr",1),second):
            packet=dict(choices=[dict(finish_reason="tool_calls",message=dict(tool_calls=[first,last]))])
            with patch.object(assistant.vision,"_exchange",return_value=packet):
                with self.assertRaises(ValueError):
                    assistant.schedule("按次序执行",["lung","anatomy"],batch=last is not second)
        params=self.plan.model_copy(update={"mode":"both"})
        with patch.object(assistant,"schedule",side_effect=ValueError),patch.object(
                rad,"run",return_value=dict(text="检查")):
            records=rad.consult(params,self.stack,"test",Event(),lambda _:None)
            self.assertEqual([row["tool"] for row in records],params.tools())
            self.assertTrue(all(row["via"]=="按计划执行" for row in records))

    def test_missing_runtime_fails_closed(self):
        with patch.object(rad.routing,"PYTHON",Path("missing/python")):
            with self.assertRaises(rad.Problem):
                rad.run("lung",self.plan,self.stack,Event())
        stop = Event()
        stop.set()
        with self.assertRaises(InterruptedError):
            rad.consult(self.plan,self.stack,"test",stop,lambda _:None)
