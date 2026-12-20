# 数字人来源

`web/portrait/feina.png` 取自同一项目 v1 的 `backend/avatar_engine/data/images/feina00.png`。该素材沿用原项目的使用条件。

`src/feina/avatar/tha.py` 参考 v1 FeinaAvatar 的 45 维姿态映射和 ezvtuber-rt 的 THA3 ONNX 图接口重新实现。保留 [EasyVtuber 许可](LICENSE-avatar) 和 [ezvtuber-rt 许可](LICENSE-ezvtuber)。原实现来源为 [EasyVtuber](https://github.com/GunwooHan/EasyVtuber) 和 [ezvtuber-rt](https://github.com/zpeng11/ezvtuber-rt)。

`scripts/install_tha.py` 按需从 ezvtuber-rt 的 0.0.1 发布包提取 THA3 Separable FP16 的 decomposer 和 merge 两个模型，校验文件摘要。权重存放在 `var/tha/`，不纳入 Git。代码许可不代替上游模型与立绘的使用条件。
