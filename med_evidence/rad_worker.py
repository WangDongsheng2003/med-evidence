"""CPU inference in an optional, isolated Python environment. No network calls."""
import json
import io
import runpy
from pathlib import Path
import sys

import numpy as np
import torch
from torch import nn


def chest(image, checkpoint):
    from torchvision.models import densenet121
    from safetensors.torch import load_file

    network = densenet121(weights=None, num_classes=18)
    network.features.conv0 = nn.Conv2d(1, 64, 7, 2, 3, bias=False)
    network.load_state_dict(load_file(str(checkpoint)), strict=True)
    h, w = image.shape
    side = min(h, w)
    y, x = (h-side)//2, (w-side)//2
    square = torch.from_numpy(image[y:y+side, x:x+side]).float()[None, None]
    scaled = nn.functional.interpolate(square, (224, 224), mode="bilinear",
                                       align_corners=False, antialias=True)
    # Raw sigmoid scores, without operating point rescaling.
    scores = network.eval()((scaled / 255 * 2 - 1) * 1024).sigmoid()[0]
    return {"scores": scores.tolist()}


def lung_detector(checkpoint):
    from monai.apps.detection.networks.retinanet_detector import RetinaNetDetector
    from monai.apps.detection.networks.retinanet_network import RetinaNet, resnet_fpn_feature_extractor
    from monai.apps.detection.utils.anchor_utils import AnchorGeneratorWithAnchorShape
    from monai.networks.nets.resnet import resnet50

    # Geometry of the MONAI lung_nodule_ct_detection bundle.
    backbone = resnet50(spatial_dims=3, n_input_channels=1, conv1_t_stride=(2, 2, 1),
                        conv1_t_size=(7, 7, 7))
    features = resnet_fpn_feature_extractor(backbone, 3, False, [1, 2], None)
    anchors = AnchorGeneratorWithAnchorShape(feature_map_scales=[1, 2, 4],
                                            base_anchor_shapes=[[6, 8, 4], [8, 6, 5], [10, 10, 6]])
    params = dict(spatial_dims=3, num_classes=1, size_divisible=[16, 16, 8])
    model = RetinaNet(**params, num_anchors=3, feature_extractor=features, use_list_output=False)
    model.load_state_dict(torch.load(checkpoint, map_location="cpu", weights_only=True), strict=True)
    detector = RetinaNetDetector(model, anchors, **params)
    detector.set_target_keys(box_key="box", label_key="label")
    detector.set_box_selector_parameters(score_thresh=0.02, topk_candidates_per_level=1000,
                                         nms_thresh=0.22, detections_per_img=300)
    return detector.eval()


def detect(data, checkpoint):
    # MONAI reads the spatial axes in RAS x,y,z order. Pad only if needed.
    detector = lung_detector(checkpoint)
    roi = (160, 160, 80)
    detector.set_sliding_window_inferer(roi_size=roi, sw_batch_size=1, overlap=.25,
                                         mode="constant", device="cpu")
    volume = torch.from_numpy(data).clamp_(-1024, 300).add_(1024).div_(1324)
    boxes = detector([volume[None]], use_inferer=any(x>y for x,y in zip(data.shape,roi)))[0]
    order = boxes["label_scores"].argsort(descending=True)
    return {"count": len(order), "boxes": boxes["box"][order[:10]].tolist(),
            "scores": boxes["label_scores"][order[:10]].tolist()}


def anatomy_model(checkpoint):
    from dynamic_network_architectures.architectures.unet import PlainConvUNet

    # The pinned training checkpoint also contains NumPy logging scalars.
    with torch.serialization.safe_globals([np.core.multiarray.scalar, np.dtype,
                                          type(np.dtype("float64")), type(np.dtype("float32"))]):
        state = torch.load(checkpoint, weights_only=True, map_location="cpu")["network_weights"]
    classes = state["decoder.seg_layers.3.weight"].shape[0]
    net = PlainConvUNet(input_channels=1, n_stages=5, features_per_stage=[32, 64, 128, 256, 320],
                        conv_op=nn.Conv3d, kernel_sizes=[(3,3,3)]*5, strides=[1,2,2,2,2],
                        n_conv_per_stage=2, n_conv_per_stage_decoder=2, num_classes=classes,
                        conv_bias=True, norm_op=nn.InstanceNorm3d, norm_op_kwargs={"affine":True},
                        nonlin=nn.LeakyReLU, nonlin_kwargs={"inplace":True})
    net.load_state_dict(state, strict=True)
    return net.eval()


def segment(data, checkpoint):
    from monai.inferers import sliding_window_inference

    plans = json.loads((checkpoint.parents[1]/"plans.json").read_text(encoding="utf8"))
    stats = plans["foreground_intensity_properties_per_channel"]["0"]
    np.clip(data, stats["percentile_00_5"], stats["percentile_99_5"], out=data)
    data -= stats["mean"]
    data /= stats["std"]
    volume = torch.from_numpy(np.ascontiguousarray(data.T))[None,None]
    net = anatomy_model(checkpoint)
    # Bound peak CPU memory for the 3 mm network by using smaller patches.
    out = sliding_window_inference(volume, (64,64,64), 1, net, overlap=.5, mode="gaussian")
    if not torch.isfinite(out).all():
        raise ValueError("non-finite segmentation")
    mask = out.argmax(dim=1)[0].byte().numpy().T
    np.save("labels.npy", mask, allow_pickle=False)
    return {"classes": int(out.shape[1])}


def mri_segment(data, checkpoint):
    from dynamic_network_architectures.architectures.unet import PlainConvUNet
    from monai.inferers import sliding_window_inference
    # The isolated worker imports only this sibling file. No Python from the model folder.
    read = runpy.run_path(str(Path(__file__).with_name("mri.py")))["entries"]
    plans, labels, weights = read(checkpoint,weights=True)
    conf = plans["configurations"]["3d_fullres"]
    with torch.serialization.safe_globals([np.core.multiarray.scalar,np.dtype,
                                          type(np.dtype("float64")),type(np.dtype("float32"))]):
        state = torch.load(io.BytesIO(weights),map_location="cpu",weights_only=True)["network_weights"]
    arch = conf.get("architecture",{})
    if arch.get("network_class_name",conf.get("UNet_class_name","")).split(".")[-1]!="PlainConvUNet":
        raise ValueError("unsupported MRI architecture")
    args = arch.get("arch_kwargs",{})
    strides = args.get("strides",conf.get("pool_op_kernel_sizes"))
    kernels = args.get("kernel_sizes",conf.get("conv_kernel_sizes"))
    stages = len(strides)
    features = args.get("features_per_stage") or [
        min(conf["UNet_base_num_features"]*2**i,conf["unet_max_num_features"]) for i in range(stages)]
    enc = args.get("n_conv_per_stage",conf.get("n_conv_per_stage_encoder"))
    dec = args.get("n_conv_per_stage_decoder",conf.get("n_conv_per_stage_decoder"))
    if not (3<=stages<=6 and max(features)<=512 and max([*enc,*dec])<=5 and
            all(len(k)==3 and set(k)<={1,3} for k in kernels) and
            all(len(s)==3 and set(s)<={1,2} for s in strides)):
        raise ValueError("unexpected model shape")
    model = PlainConvUNet(1,stages,features,nn.Conv3d,kernels,strides,enc,len(labels),dec,
                        conv_bias=True,norm_op=nn.InstanceNorm3d,norm_op_kwargs={"affine":True},
                        nonlin=nn.LeakyReLU,nonlin_kwargs={"inplace":True})
    model.load_state_dict(state,strict=True)
    del state, weights
    axes = plans["transpose_forward"]
    data = np.ascontiguousarray(data.T.transpose(axes),dtype=np.float32)
    mask = data!=0 if conf["use_mask_for_norm"][0] else np.ones_like(data,dtype=bool)
    if not mask.any() or data[mask].std()<1e-8:
        raise ValueError("constant MRI")
    data[mask] = (data[mask]-data[mask].mean())/data[mask].std()
    tensor = torch.from_numpy(data)[None,None]
    output = sliding_window_inference(tensor,(64,64,64),1,model.eval(),overlap=.5,mode="gaussian")
    if not torch.isfinite(output).all():
        raise ValueError("invalid MRI output")
    result = output.argmax(dim=1)[0].byte().numpy().transpose(np.argsort(axes)).T
    np.save("labels.npy",result,allow_pickle=False)
    return {"classes":len(labels)}


def main():
    torch.set_num_threads(4)
    task, path, *shape = sys.argv[1:]
    image = np.load("pixels.npy", allow_pickle=False)
    if shape:
        from scipy.ndimage import zoom
        target = tuple(map(int,shape))
        if target != image.shape:
            image = zoom(image, np.divide(target, image.shape), order=1, mode="nearest")
    with torch.inference_mode():
        run = {"cxr":chest, "lung":detect, "anatomy":segment, "mri":mri_segment}[task]
        result = run(image, Path(path))
    Path("result.json").write_text(json.dumps(result, allow_nan=False),encoding="utf8")


if __name__ == "__main__":
    main()
