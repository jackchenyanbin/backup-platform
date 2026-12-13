# -*- coding: utf-8 -*-
"""组件实现包：一组件一模块，只依赖 deploykit 框架层（common/runner/bundle_generic）。

每个模块暴露 register()，由 deploykit.register_all 统一调用。
"""