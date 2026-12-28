"""Convert one specific legacy chest checkpoint offline. Never accepts uploads."""
import collections
import hashlib
from io import BytesIO
from pathlib import Path
import pickle
import types


ORIGINAL = "56524913dd16a906422e8d8b66a7a5c46be1d82eb7ac012d8103776f1aa68899"
CONVERTED = "90a0bd9b716c24f9c458433d8367cd3af852a9012433ed03be4bbd85d5729952"


def convert(data):
    if hashlib.sha256(data).hexdigest() != ORIGINAL:
        raise ValueError("Unexpected file. Check the release and file digest.")
    import torch
    from torch import nn
    from torchvision.models import densenet121
    from safetensors.torch import save

    # The legacy archive embeds module classes. Substitute empty containers
    # and never execute the archived model's forward method or source text.
    allowed = {obj.__module__+"."+obj.__name__: obj for obj in (
        collections.OrderedDict,nn.Conv2d,nn.Linear,nn.MaxPool2d,nn.AvgPool2d,
        nn.BatchNorm2d,nn.Sequential,nn.ReLU,torch._utils._rebuild_tensor_v2,
        torch._utils._rebuild_parameter)}
    allowed.update({"torch.FloatStorage":torch.FloatStorage,"torch.LongStorage":torch.LongStorage})
    for name in ("DenseNet","_DenseLayer","_DenseBlock","_Transition"):
        allowed["torchxrayvision.models."+name] = type(name,(nn.Module,),{})

    class Reader(pickle.Unpickler):
        def find_class(self, module, name):
            key = module+"."+name
            if key not in allowed:
                raise pickle.UnpicklingError("Unsupported archive type")
            return allowed[key]

    def read(stream, **kwargs):
        return Reader(stream, **kwargs).load()

    loader = types.SimpleNamespace(Unpickler=Reader,load=read,__name__="chest_archive")
    # weights_only does not implement the old module persistent ID format.
    original = torch.load(BytesIO(data),map_location="cpu",pickle_module=loader,weights_only=False)
    model = densenet121(weights=None,num_classes=18)
    model.features.conv0 = nn.Conv2d(1,64,7,2,3,bias=False)
    model.load_state_dict(original.state_dict(),strict=True)
    result = save(model.state_dict())
    if hashlib.sha256(result).hexdigest()!=CONVERTED:
        raise ValueError("Unexpected conversion. Check the pinned runtime versions.")
    return result


def main():
    folder = Path(__file__).resolve().parents[1]/"local"/"torchxrayvision"
    inputs = list(folder.glob("*.pt"))
    if len(inputs)!=1 or inputs[0].stat().st_size!=28382008:
        raise SystemExit("Place just the original 28,382,008-byte .pt in local/torchxrayvision.")
    data = convert(inputs[0].read_bytes())
    target = folder/"chest.safetensors"
    if target.exists():
        if target.read_bytes()!=data:
            raise SystemExit("A different chest.safetensors file exists. Nothing overwritten.")
        print("Existing chest.safetensors verified.")
    else:
        with target.open("xb") as stream:
            stream.write(data)
        print("Prepared chest.safetensors.")


if __name__=="__main__":
    main()
