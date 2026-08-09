# 自动化效率分析

> 项目骨架已就绪，具体功能待定。

## 项目结构

```
自动化效率分析/
├── src/
│   └── automation_effi_analysis/   # 主代码包
├── tests/                          # 单元测试
├── docs/                           # 文档
├── data/
│   ├── raw/                        # 原始数据
│   ├── processed/                  # 处理后的数据
│   └── output/                     # 分析输出/报告
├── pyproject.toml                  # 项目配置与依赖
└── README.md
```

## 环境准备

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
pip install -e .
```

## 运行测试

```bash
pytest
```
