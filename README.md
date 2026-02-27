# IP 地址查询系统

一个高性能的 IP 地址查询系统，支持 IPv4/IPv6 双协议，提供本地 IP 库查询和外部 API 查询，配备图形用户界面和命令行接口。

## 🌟 功能特性

- **高性能异步服务器**：基于 Aiohttp 的异步架构，支持大规模并发查询
- **双协议支持**：同时支持 IPv4 和 IPv6 地址查询
- **本地 IP 库**：使用纯真 IP 库（qqwry）进行离线查询
- **多源查询**：支持外部 API（ip-api）进行补充查询
- **智能缓存**：LRU 缓存机制，提升查询性能
- **GUI 客户端**：友好的 Tkinter 图形界面
- **批量导入**：支持从 Excel 文件批量导入 IP 地址
- **多格式导出**：导出结果到 Excel、Word 等格式
- **并发处理**：客户端/服务器端均支持多线程并发
- **实时日志**：详细的查询日志和性能监控

## 📂 项目结构

```
IP/
├── server.py              # 异步 IP 查询服务器
├── client.py              # GUI 客户端应用
├── test.py                # 测试脚本
├── config.json            # 配置文件
├── logs/                  # 日志目录
└── qqwry-main/            # IP 库数据
    ├── qqwry.py           # IP 库解析模块
    ├── qqwry.dat          # IP 库数据文件
    └── LICENSE
```

## 🚀 快速开始

### 环境要求

- Python 3.7+
- Windows/Linux/Mac

### 依赖包安装

```bash
pip install aiohttp pandas openpyxl python-docx requests
```

### 1. 启动服务器

```bash
python server.py
```

服务器将在 `http://127.0.0.1:5003` 启动，显示以下信息：

```
============================================================
🔥 高性能异步 IP 查询服务器 (非内存加载优化版)
📂 IP 库路径: D:\contract\codeScript\IP\qqwry-main\qqwry.dat
🌐 服务器端口: 5003
⚡ IPv4工作协程数: 200
🛡️  IPv6工作协程数: 5
💾 缓存容量: 20000
============================================================
```

### 2. 运行客户端

```bash
python client.py
```

启动 GUI 应用，可进行以下操作：
- 单个 IP 查询
- 批量 Excel 导入查询
- 本地 IP 库查询
- 外部 API 查询
- 结果导出到 Excel/Word

## ⚙️ 配置说明

编辑 `config.json` 文件进行配置：

```json
{
  "db_path": "id_location.db",          // 数据库路径
  "port": 5003,                         // 服务器端口
  "max_db_connections": 20,             // 最大数据库连接数
  "max_workers": 15,                    // 客户端最大工作线程数
  "enable_memory_cache": true,          // 是否启用内存缓存
  "memory_cache_size": 5000,            // 缓存大小
  "api_timeout": 5,                     // API 超时时间（秒）
  "log_level": "INFO"                   // 日志级别
}
```

### 服务器配置（server.py 中）

```python
QQWRY_PATH = r"D:\contract\codeScript\IP\qqwry-main\qqwry.dat"  # IP 库路径
PORT = 5003                            # 服务器端口
WORKER_COUNT = 200                     # IPv4 工作协程数
API_WORKER_COUNT = 5                   # IPv6/API 工作协程数
MAX_CONCURRENT_QUERIES = 200           # 最大并发查询数
CACHE_SIZE = 20000                     # 缓存容量
```

## 📡 API 接口

### 查询端点

#### 1. 单个 IP 查询

**请求：**
```http
POST /query
Content-Type: application/json

{"ip": "8.8.8.8"}
```

**响应：**
```json
{
  "ip": "8.8.8.8",
  "source": "local",
  "country": "美国",
  "region": "加州",
  "city": "山景城",
  "isp": "Google",
  "timestamp": "2026-02-27T10:30:45"
}
```

#### 2. 批量查询

**请求：**
```http
POST /batch_query
Content-Type: application/json

{"ips": ["8.8.8.8", "1.1.1.1"]}
```

#### 3. 本地库查询

**请求：**
```http
GET /query_local?ip=8.8.8.8
```

#### 4. 外部 API 查询

**请求：**
```http
GET /query_external?ip=8.8.8.8
```

## 🔍 使用示例

### Python 脚本调用

```python
import requests
import json

# 查询单个IP
response = requests.post(
    'http://127.0.0.1:5003/query',
    json={'ip': '8.8.8.8'}
)
print(response.json())

# 批量查询
response = requests.post(
    'http://127.0.0.1:5003/batch_query',
    json={'ips': ['8.8.8.8', '1.1.1.1', '114.114.114.114']}
)
results = response.json()
for result in results:
    print(result)
```

### 客户端 GUI 操作

1. 启动客户端 (`python client.py`)
2. 在输入框中输入 IP 或导入 Excel 文件
3. 选择查询方式（本地库/外部 API）
4. 点击查询按钮
5. 导出结果到 Excel 或 Word 文件

## 📊 性能指标

- **单 IP 查询延时**：< 1ms（本地库）
- **并发能力**：支持 200+ 并发查询
- **缓存命中率**：>80%（典型场景）
- **内存占用**：200-300MB（启用完整缓存）

## 🧪 测试

运行测试脚本：

```bash
python test.py
```

## 📝 日志

日志文件存储在 `logs/` 目录中，包含：
- 查询日志
- 错误日志
- 性能日志

## 🐛 故障排除

### 问题：无法连接到服务器

**解决方案：**
1. 确认服务器已启动
2. 检查防火墙设置
3. 确认 IP 和端口配置正确

### 问题：IP 库路径错误

**解决方案：**
1. 检查 `QQWRY_PATH` 配置
2. 确保 `qqwry.dat` 文件存在
3. 检查文件权限

### 问题：查询结果为空

**解决方案：**
1. 检查 IP 格式是否正确
2. 尝试使用外部 API 查询
3. 检查网络连接

## 📄 许可证

详见 [qqwry-main/LICENSE](qqwry-main/LICENSE)

## 🤝 贡献

欢迎提交 Issue 和 Pull Request！

## 📧 联系方式

如有问题或建议，请提交 Issue。

---

**最后更新**：2026-02-27
