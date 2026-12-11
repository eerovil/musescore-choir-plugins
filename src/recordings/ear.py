"""What the model hears in a recording (eerovil/eeron-omat-taskit#425, eeron-omat-taskit#426): how strongly each of the 88 piano notes sounds,
FPS times a second, plus the loudness and the plain chroma the simple method uses.

The network is Spotify's basic-pitch (Copyright 2022 Spotify AB, Apache License 2.0; NOTICE.md), with
the weight names of its PyTorch port, basic-pitch-torch, so that the port's weight file loads here too.
choir.pth is the same network trained further on a male choir's concerts: about 17,000 weights. choir-bars.pth is trained
on the same choir in another way, with the sound moved to the printed pitch: fine.py places the bars with it."""
import subprocess
import numpy as np

SR, HOP, POOL = 22050, 256, 16
FPS = SR / HOP / POOL  # 5.38 frames a second, the decoder's clock (place.py)
WINDOW, FRAMES = SR * 2 - HOP, 172  # the network reads two seconds at a time: samples, and frames out
FMIN, THIRDS = 27.5, 36  # the lowest piano note; three steps a semitone
BINS = min(int(np.ceil(12 * np.log2(8))) + 88, int(np.floor(12 * np.log2(SR / 2 / FMIN)))) * 3


def audio(path):
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32)


def pool(x, k=POOL, how=np.mean):
    n = len(x) // k * k
    return how(x[:n].reshape(-1, k, *x.shape[1:]), 1)


def network(weights=None, device="cpu"):
    """The note network: forward(samples, shift) gives (notes, note starts), each [batch, frame, 88].
    shift moves the heard pitch, in thirds of a semitone: one number, or one for each of the batch."""
    import torch
    from torch import nn
    from torch.nn import functional as F
    from nnAudio.features import CQT2010v2
    up = [int(round(36 * np.log2(h))) for h in (0.5, 1, 2, 3, 4, 5, 6, 7)]  # where each harmonic sits

    class Net(nn.Module):
        def __init__(self):  # the names are the weight file's
            super().__init__()
            bn = lambda n: nn.BatchNorm2d(n, eps=0.001)
            self.bn_layer = bn(1)
            self.conv_contour = nn.Sequential(nn.Conv2d(8, 8, (3, 39), padding="same"), bn(8), nn.ReLU(),
                                              nn.Conv2d(8, 1, 5, padding="same"), nn.Sigmoid())
            self.conv_note = nn.Sequential(nn.Conv2d(1, 32, 7, stride=(1, 3)), nn.ReLU(),
                                           nn.Conv2d(32, 1, (7, 3), padding="same"), nn.Sigmoid())
            self.conv_onset_pre = nn.Sequential(nn.Conv2d(8, 32, 5, stride=(1, 3)), bn(32), nn.ReLU())
            self.conv_onset_post = nn.Sequential(nn.Conv2d(33, 1, 3, padding="same"), nn.Sigmoid())
            # kept out of the saved weights: it is the same for every network
            object.__setattr__(self, "cqt", CQT2010v2(sr=SR, hop_length=HOP, fmin=FMIN, n_bins=BINS,
                                                      bins_per_octave=THIRDS, verbose=False).to(device))

        def picture(self, x):
            """The log spectrum of each window, scaled 0 to 1."""
            with torch.no_grad():
                p = 10 * torch.log10(torch.square(self.cqt(x).transpose(1, 2)) + 1e-10)
                p = p - p.amin((1, 2), keepdim=True)
                return torch.nan_to_num(p / p.amax((1, 2), keepdim=True), nan=0.0)

        def forward(self, x, shift=0):
            z = self.picture(x)
            if np.any(shift):
                i = torch.arange(BINS, device=z.device) - torch.as_tensor(shift, device=z.device).reshape(-1, 1)
                z = z.gather(2, i.clamp(0, BINS - 1)[:, None].expand(len(z), *z.shape[1:])) * ((i >= 0) & (i < BINS))[:, None]
            z = self.bn_layer(z.unsqueeze(1)).squeeze(1)
            z = torch.stack([F.pad(z[:, :, u:], (0, u)) if u >= 0 else F.pad(z[:, :, :u], (-u, 0)) for u in up], 1)[..., :264]
            n = self.conv_note(F.pad(self.conv_contour(z), (2, 2, 3, 3)))
            o = self.conv_onset_post(torch.cat([n, self.conv_onset_pre(F.pad(z, (1, 1, 2, 2)))], 1))
            return n.squeeze(1), o.squeeze(1)

    net = Net()
    if weights: net.load_state_dict(torch.load(weights, weights_only=True, map_location="cpu"))
    return net.to(device).eval()


def notes(weights, y, batch=8, k=POOL, pitch=None, starts=False):
    """[frame, 88]: how strongly each note sounds, k of the network's own frames to one; with starts, a pair with how strongly
    each note starts. pitch: (seconds, semitones from the print) moves the sound to the print before it is read.
    On the graphics card when it has room, else the processor."""
    import torch

    def run(device):
        net = network(weights, device)
        over = 30; step = (FRAMES - over) * HOP; out = [], []; shift = 0
        z = np.concatenate([np.zeros(over // 2 * HOP, np.float32), y, np.zeros(WINDOW, np.float32)])
        at = range(0, len(z) - WINDOW, step)
        with torch.no_grad():
            for i in range(0, len(at), batch):
                x = torch.from_numpy(np.stack([z[s:s + WINDOW] for s in at[i:i + batch]])).to(device)
                if pitch: shift = -np.round(3 * np.interp((np.array(at[i:i + batch]) + WINDOW / 2) / SR - over // 2 * HOP / SR, *pitch)).astype(int)
                for x, o in zip(net(x, shift), out): o.append(x[:, over // 2:over // 2 + step // HOP].reshape(-1, 88).cpu().numpy())
        on = pool(np.concatenate(out[0]), k)
        return (on, pool(np.concatenate(out[1]), k, np.max)) if starts else on
    if torch.cuda.is_available():
        try: return run("cuda")
        except torch.OutOfMemoryError: torch.cuda.empty_cache()
    return run("cpu")


def sound(y):
    """(chroma [frame, 12], loudness in dB, flatness): two minutes at a time, so a concert fits in memory."""
    import librosa
    one = HOP * POOL; n = one * 640; pad = one * 16; C, R, L = [], [], []
    for a in range(0, len(y) // one * one, n):
        lo = max(0, a - pad); z = y[lo:min(len(y), a + n + pad)]; s = (a - lo) // one; m = min(n, len(y) - a) // one
        C.append(pool(librosa.feature.chroma_cqt(y=z, sr=SR, hop_length=2 * HOP).T, POOL // 2)[s:s + m])
        R.append(pool(librosa.feature.rms(y=z, frame_length=4096, hop_length=HOP)[0])[s:s + m])
        L.append(pool(librosa.feature.spectral_flatness(y=z, n_fft=4096, hop_length=HOP)[0])[s:s + m])
    return np.concatenate(C).astype(np.float32), 20 * np.log10(np.concatenate(R) + 1e-7), np.concatenate(L)
