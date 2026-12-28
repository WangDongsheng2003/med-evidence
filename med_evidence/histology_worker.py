"""Isolated CPU encoder. Only return cosines, never tiles or feature vectors."""
import json
from pathlib import Path
import sys


def encode(model, pixels, anchor):
    import torch
    with torch.inference_mode():
        rgb = pixels.permute(0,3,1,2).float()/255
        mean = torch.tensor([.485,.456,.406])[:,None,None]
        std = torch.tensor([.229,.224,.225])[:,None,None]
        batches = ((batch-mean)/std for batch in rgb.split(4))
        x = torch.cat([model(pixel_values=batch).last_hidden_state[:,0] for batch in batches])
        norms = x.norm(dim=1,keepdim=True)
        if x.shape!=(len(rgb),1024) or not torch.isfinite(norms).all() or (norms<=0).any():
            raise ValueError("invalid representations")
        unit = x/norms
        return (unit@unit[anchor]).clamp(-1,1).tolist()


def load_encoder(path):
    import torch
    from safetensors.torch import load_file
    from transformers import Dinov2Config, Dinov2Model

    params = load_file(str(path),device="cpu")
    config = Dinov2Config(image_size=224,patch_size=16,hidden_size=1024,num_hidden_layers=24,
                          num_attention_heads=16,mlp_ratio=4,layer_norm_eps=1e-6,
                          use_mask_token="embeddings.mask_token" in params)
    with torch.device("meta"):
        model = Dinov2Model(config)
    model.load_state_dict(params,strict=True,assign=True)
    return model.eval()


def main():
    buf = bytearray(sys.stdin.buffer.read(16*224*224*3+1))
    n,remainder = divmod(len(buf),224*224*3)
    anchor = int(sys.argv[1])
    if remainder or not 2<=n<=16 or not 0<=anchor<n:
        raise ValueError("invalid image grid")
    import torch
    torch.set_num_threads(4)
    model = load_encoder(Path("local/phikon-v2/model.safetensors"))
    scores = encode(model,torch.frombuffer(buf,dtype=torch.uint8).reshape(n,224,224,3),anchor)
    print(json.dumps(scores,allow_nan=False))


if __name__=="__main__":
    main()
