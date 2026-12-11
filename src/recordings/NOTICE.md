# Credits for the listening model

`ear.py`'s network and the weights in `choir.pth` and `choir-bars.pth` come from **basic-pitch**
(<https://github.com/spotify/basic-pitch>), Copyright 2022 Spotify AB, under the Apache License 2.0
([LICENSE-APACHE-2.0](LICENSE-APACHE-2.0)). Rachel M. Bittner and others: "A lightweight
instrument-agnostic model for polyphonic note transcription and multipitch estimation", ICASSP 2022.

From its NOTICE: "This product includes software developed at Spotify AB (http://www.spotify.com/)."

What was changed here:

- `choir.pth` and `choir-bars.pth`: basic-pitch's published weights, trained further in December 2026 on a male choir's
  concert recordings. They hold the network's numbers only: no recordings, scores or song names. They are modified
  versions and stay under the Apache License 2.0.
- `ear.py`: the network written again in PyTorch, the contour output left out.

The starting weights were read from **basic-pitch-torch** (<https://github.com/gudgud96/basic-pitch-torch>), which
turned basic-pitch's weights into PyTorch's format. `ear.py` uses its layer names, so its weight file loads
here too. That file is not copied here.

Everything else in this folder is under the repository's MIT licence.
