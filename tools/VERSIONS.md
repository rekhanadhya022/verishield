# Pinned tool versions

Cloned on 2026-12-08 with `git clone --depth 1`.

| Tool | Repository | Commit |
|---|---|---|
| FRET | https://github.com/NASA-SW-VnV/fret | cf0f913 |
| Copilot | https://github.com/Copilot-Language/copilot | ec2c437 |
| Ogma | https://github.com/nasa/ogma | 3d29d3b |

Re-create:

```powershell
cd tools
git clone https://github.com/NASA-SW-VnV/fret.git;      git -C fret checkout cf0f913
git clone https://github.com/Copilot-Language/copilot.git; git -C copilot checkout ec2c437
git clone https://github.com/nasa/ogma.git;              git -C ogma checkout 3d29d3b
```
