# server_ip_async_win_optimized_non_memory.py - Windows 高性能异步 IP 查询服务器（非内存优化版）
import asyncio
import sys
import aiohttp
from aiohttp import web
import re
import time
import hashlib
import json
from datetime import datetime, timedelta
import os
import struct
from typing import Dict, List, Optional, Tuple, Deque, Any
from collections import OrderedDict, deque
import ipaddress
import mmap
import bisect

# ==================== 配置区域 ====================
QQWRY_PATH = r"D:\contract\codeScript\IP\qqwry-main\qqwry.dat"  # 纯真 IP 库路径
PORT = 5003  # 服务器端口
WORKER_COUNT = 200  # IPv4工作协程数
API_WORKER_COUNT = 5  # IPv6/API工作协程数
MAX_CONCURRENT_QUERIES = 200  # 最大并发查询数
CACHE_SIZE = 20000  # 缓存容量

# 外部 API 配置
EXTERNAL_APIS = [
    {
        "name": "ip-api",
        "url_template": "http://ip-api.com/json/{ip}?fields=status,message,country,regionName,city,isp,org,as,query&lang=zh-CN",
        "rate_limit": 30,
        "rate_window": 70,
        "supports_ipv6": True
    }
]

print("=" * 60)
print("🔥 高性能异步 IP 查询服务器 (非内存加载优化版)")
print(f"📂 IP 库路径: {QQWRY_PATH}")
print(f"🌐 服务器端口: {PORT}")
print(f"⚡ IPv4工作协程数: {WORKER_COUNT}")
print(f"🛡️  IPv6工作协程数: {API_WORKER_COUNT}")
print(f"💾 缓存容量: {CACHE_SIZE:,}")
print("=" * 60)

# ==================== 新增：字符串清理工具函数 ====================
def clean_string_for_excel(text: str) -> str:
    """
    清理字符串中的非法字符，解决乱码问题
    """
    if not text or not isinstance(text, str):
        return text if text is not None else ""
    
    # 移除控制字符（除了制表符、换行符、回车符）
    # 保留基本ASCII字符和常用中文字符范围
    cleaned_chars = []
    for char in text:
        code = ord(char)
        # 允许的范围
        if (0x0020 <= code <= 0x007E or  # 基本拉丁字母和符号
            0x4E00 <= code <= 0x9FFF or  # 中日韩统一表意文字
            0x3000 <= code <= 0x303F or  # 中日韩符号和标点
            0xFF00 <= code <= 0xFFEF or  # 全角字符
            code in [0x0009, 0x000A, 0x000D]):  # 制表符、换行符、回车符
            cleaned_chars.append(char)
        else:
            # 替换为空格或直接移除
            cleaned_chars.append(' ')
    
    cleaned_text = ''.join(cleaned_chars)
    
    # 移除连续的空格
    cleaned_text = re.sub(r'\s+', ' ', cleaned_text).strip()
    
    # 修复破折号和连接符
    cleaned_text = cleaned_text.replace('–', '-').replace('—', '-')
    
    # 确保字符串不以控制字符开头
    if cleaned_text:
        first_char = ord(cleaned_text[0])
        if first_char < 0x0020 and first_char not in [0x0009, 0x000A, 0x000D]:
            cleaned_text = cleaned_text[1:]
    
    return cleaned_text

# ==================== 新增：网络类型判断函数 ====================
def get_network_type(isp: str) -> str:
    """
    根据运营商判断网络类型
    Returns: '家庭宽带', '数据流量', or '未知'
    """
    if not isp:
        return "未知"
    
    isp_lower = isp.lower()
    
    # 家庭宽带关键词
    broadband_keywords = [
        "宽带", "联通", "电信", "移动", "长城宽带", "鹏博士", 
        "有线通", "广电", "cable", "broadband", "ftth", "fttx",
        "联通宽带", "电信宽带", "移动宽带", "网通", "铁通"
    ]
    
    # 数据流量关键词
    mobile_data_keywords = [
        "移动数据", "数据上网", "公共出口", "蜂窝", "蜂窝网络",
        "mobile", "cellular", "数据", "流量", "4g", "5g", "3g",
        "lte", "nr", "移动/数据上网公共出口"
    ]
    
    # 检查是否是家庭宽带
    for keyword in broadband_keywords:
        if keyword in isp_lower:
            return "家庭宽带"
    
    # 检查是否是数据流量
    for keyword in mobile_data_keywords:
        if keyword in isp_lower:
            return "数据流量"
    
    # 特殊判断：中国移动、中国联通、中国电信的某些服务
    if "china mobile" in isp_lower or "中国移动" in isp_lower:
        if "数据" in isp_lower or "mobile" in isp_lower:
            return "数据流量"
        else:
            return "家庭宽带"
    
    if "china unicom" in isp_lower or "中国联通" in isp_lower:
        return "家庭宽带"
    
    if "china telecom" in isp_lower or "中国电信" in isp_lower:
        return "家庭宽带"
    
    # 如果包含"comms"或"communications"可能是移动网络
    if "comm" in isp_lower:
        return "数据流量"
    
    # 默认返回未知
    return "未知"

# ==================== 新增：格式化位置信息函数 ====================
def format_location(country: str, region: str, city: str) -> str:
    """格式化位置信息，清理乱码"""
    # 清理每个字段
    country_clean = clean_string_for_excel(country) if country else ""
    region_clean = clean_string_for_excel(region) if region else ""
    city_clean = clean_string_for_excel(city) if city else ""
    
    # 构建位置信息
    parts = []
    if country_clean:
        parts.append(country_clean)
    if region_clean and region_clean != city_clean:
        parts.append(region_clean)
    if city_clean:
        parts.append(city_clean)
    
    location = " ".join(parts) if parts else "位置未知"
    
    return location

# ==================== MMAP IP 库解析器 ====================
class MMapQQWry:
    """基于内存映射的高性能 IP 库解析器"""
    
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.mm = None
        self.index_start = 0
        self.index_end = 0
        self.total = 0
        self.index_offsets = []  # 索引偏移量缓存
        self.start_ips = []  # 起始IP缓存，用于二分查找
        
        print("🔄 初始化内存映射 IP 库...")
        start_time = time.time()
        
        # 打开文件并创建内存映射
        self.fp = open(filepath, 'rb')
        self.mm = mmap.mmap(self.fp.fileno(), 0, access=mmap.ACCESS_READ)
        
        # 读取索引范围
        self.index_start = struct.unpack('<I', self.mm[0:4])[0]
        self.index_end = struct.unpack('<I', self.mm[4:8])[0]
        self.total = (self.index_end - self.index_start) // 7 + 1
        
        print(f"📊 总记录数: {self.total:,}")
        
        # 预构建起始IP索引（少量内存占用）
        print("🔄 构建快速索引...")
        self._build_fast_index()
        
        init_time = time.time() - start_time
        print(f"✅ IP库初始化完成，耗时 {init_time:.2f} 秒")
        print(f"💾 索引内存占用: {len(self.start_ips) * 8 / 1024:.1f} KB")
    
    def _build_fast_index(self):
        """构建快速索引（仅存储起始IP和偏移量）"""
        # 每100条记录取一个样本，大幅减少内存使用
        sample_rate = max(1, self.total // 50000)  # 最多保留5万条索引
        
        pos = self.index_start
        count = 0
        
        while pos <= self.index_end:
            # 读取起始IP
            start_ip = struct.unpack('<I', self.mm[pos:pos+4])[0]
            record_offset = struct.unpack('<I', self.mm[pos+4:pos+7] + b'\x00')[0]
            
            if count % sample_rate == 0:
                self.start_ips.append(start_ip)
                self.index_offsets.append((pos, record_offset))
            
            pos += 7
            count += 1
        
        # 确保最后一个记录被包含
        if (count - 1) % sample_rate != 0:
            pos = self.index_end - 6  # 最后一个记录的位置
            start_ip = struct.unpack('<I', self.mm[pos:pos+4])[0]
            record_offset = struct.unpack('<I', self.mm[pos+4:pos+7] + b'\x00')[0]
            self.start_ips.append(start_ip)
            self.index_offsets.append((pos, record_offset))
    
    def _ip_to_int(self, ip: str) -> int:
        """IP 地址转整数"""
        parts = ip.split('.')
        return (int(parts[0]) << 24) + (int(parts[1]) << 16) + (int(parts[2]) << 8) + int(parts[3])
    
    def _int_to_ip(self, num: int) -> str:
        """整数转 IP 地址"""
        return f"{num >> 24 & 0xFF}.{(num >> 16) & 0xFF}.{(num >> 8) & 0xFF}.{num & 0xFF}"
    
    def _read_string(self, offset: int) -> str:
        """从内存映射中读取字符串"""
        if offset >= len(self.mm):
            return ""
        
        bytes_list = []
        while offset < len(self.mm) and self.mm[offset] != 0:
            bytes_list.append(self.mm[offset])
            offset += 1
        
        if not bytes_list:
            return ""
        
        byte_data = bytes(bytes_list)
        try:
            return byte_data.decode('gbk', errors='replace').strip()
        except:
            try:
                return byte_data.decode('gb18030', errors='replace').strip()
            except:
                return byte_data.decode('utf-8', errors='replace').strip()
    
    def search(self, ip: str) -> Optional[Dict]:
        """查询 IP 地址（使用二分查找）"""
        ip_int = self._ip_to_int(ip)
        
        # 第一步：在样本索引中二分查找
        idx = bisect.bisect_right(self.start_ips, ip_int) - 1
        if idx < 0:
            return None
        
        # 第二步：在样本索引对应的范围内线性搜索
        pos, _ = self.index_offsets[idx]
        
        # 确定搜索范围
        if idx < len(self.index_offsets) - 1:
            next_pos, _ = self.index_offsets[idx + 1]
        else:
            next_pos = self.index_end
        
        # 线性搜索（范围较小）
        while pos <= next_pos:
            start_ip = struct.unpack('<I', self.mm[pos:pos+4])[0]
            record_offset = struct.unpack('<I', self.mm[pos+4:pos+7] + b'\x00')[0]
            
            # 读取结束IP
            end_ip = struct.unpack('<I', self.mm[record_offset:record_offset+4])[0]
            
            if start_ip <= ip_int <= end_ip:
                # 找到匹配记录
                country_offset = record_offset + 4
                mode = self.mm[country_offset]
                
                country = ""
                area = ""
                
                if mode == 0x01:
                    # 重定向模式1
                    country_offset = struct.unpack('<I', self.mm[country_offset+1:country_offset+4] + b'\x00')[0]
                    mode2 = self.mm[country_offset]
                    
                    if mode2 == 0x02:
                        country_offset2 = struct.unpack('<I', self.mm[country_offset+1:country_offset+4] + b'\x00')[0]
                        country = self._read_string(country_offset2)
                        area = self._read_string(country_offset + 4)
                    else:
                        country = self._read_string(country_offset)
                        area = self._read_string(country_offset + len(country) + 1)
                
                elif mode == 0x02:
                    # 重定向模式2
                    country_offset = struct.unpack('<I', self.mm[country_offset+1:country_offset+4] + b'\x00')[0]
                    country = self._read_string(country_offset)
                    area = self._read_string(country_offset + len(country) + 1)
                
                else:
                    # 直接模式
                    country = self._read_string(country_offset)
                    area = self._read_string(country_offset + len(country) + 1)
                
                # 清理数据
                cz88_net = "CZ88.NET"
                if country and cz88_net in country:
                    country = country.replace(cz88_net, "").strip()
                if area and cz88_net in area:
                    area = area.replace(cz88_net, "").strip()
                
                if country == area:
                    area = ""
                
                full_location = country
                if area:
                    full_location += f" {area}"
                
                return {
                    'start_ip': self._int_to_ip(start_ip),
                    'end_ip': self._int_to_ip(end_ip),
                    'country': country,
                    'area': area,
                    'full_location': full_location.strip()
                }
            
            pos += 7
        
        return None
    
    def close(self):
        """关闭资源"""
        if self.mm:
            self.mm.close()
        if self.fp:
            self.fp.close()

# 全局 IP 库实例
try:
    ip_library = MMapQQWry(QQWRY_PATH)
except Exception as e:
    print(f"❌ 初始化IP库失败: {e}")
    exit(1)

# ==================== 异步缓存管理器 ====================
class AsyncCacheManager:
    """异步缓存管理器"""
    
    def __init__(self, capacity: int = CACHE_SIZE):
        self.memory_cache = OrderedDict()
        self.capacity = capacity
        self.hits = 0
        self.misses = 0
        self._lock = asyncio.Lock()
    
    def _hash_key(self, key: str) -> str:
        """计算键的哈希值"""
        return hashlib.md5(key.encode()).hexdigest()[:12]
    
    async def get(self, key: str) -> Optional[Dict]:
        """获取缓存"""
        cache_key = f"ip:{self._hash_key(key)}"
        
        # 快速无锁检查（Python的GIL确保基础操作原子性）
        if cache_key in self.memory_cache:
            cache_data = self.memory_cache[cache_key]
            if time.time() < cache_data["expires"]:
                self.hits += 1
                return cache_data
        
        self.misses += 1
        return None
    
    async def set(self, key: str, value: Dict, ttl: int = 3600):
        """设置缓存"""
        cache_key = f"ip:{self._hash_key(key)}"
        
        async with self._lock:
            self.memory_cache[cache_key] = {
                "data": value,
                "expires": time.time() + ttl
            }
            
            # 维护LRU顺序
            self.memory_cache.move_to_end(cache_key)
            
            # 清理过期缓存（批量）
            if len(self.memory_cache) > self.capacity:
                now = time.time()
                expired_keys = []
                
                for k, v in list(self.memory_cache.items())[:100]:
                    if v["expires"] < now:
                        expired_keys.append(k)
                
                for k in expired_keys:
                    self.memory_cache.pop(k, None)
                
                # 如果还是超过容量，移除最旧的
                while len(self.memory_cache) > self.capacity:
                    self.memory_cache.popitem(last=False)
    
    async def clear(self):
        """清空缓存"""
        async with self._lock:
            self.memory_cache.clear()
            self.hits = 0
            self.misses = 0
    
    def stats(self) -> Dict:
        """获取缓存统计"""
        total = self.hits + self.misses
        hit_rate = self.hits / max(total, 1)
        
        # 清理过期缓存
        now = time.time()
        expired_keys = []
        for key, value in list(self.memory_cache.items()):
            if value["expires"] < now:
                expired_keys.append(key)
        
        for key in expired_keys:
            self.memory_cache.pop(key, None)
        
        return {
            'memory_size': len(self.memory_cache),
            'memory_capacity': self.capacity,
            'hits': self.hits,
            'misses': self.misses,
            'hit_rate': hit_rate,
            'total_requests': total
        }

# 全局缓存实例
cache_manager = AsyncCacheManager()

# ==================== API 速率限制器 ====================
class APIRateLimiter:
    """API 速率限制器（简化版）"""
    
    def __init__(self, max_requests: int = 30, time_window: int = 70):
        self.max_requests = max_requests
        self.time_window = time_window
        self.request_times = deque(maxlen=max_requests * 2)
        self.lock = asyncio.Lock()
        self.success_count = 0
        self.fail_count = 0
    
    async def can_make_request(self) -> bool:
        """检查是否可以发送请求"""
        async with self.lock:
            now = time.time()
            
            # 清理过期的请求记录
            cutoff_time = now - self.time_window
            while self.request_times and self.request_times[0] < cutoff_time:
                self.request_times.popleft()
            
            # 检查是否超过限制
            if len(self.request_times) >= self.max_requests:
                return False
            
            self.request_times.append(now)
            return True
    
    def record_success(self):
        """记录成功请求"""
        self.success_count += 1
    
    def record_failure(self):
        """记录失败请求"""
        self.fail_count += 1
    
    def get_stats(self) -> Dict:
        """获取统计信息"""
        now = time.time()
        active = len([t for t in self.request_times if t > now - self.time_window])
        
        return {
            'active_requests': active,
            'max_requests': self.max_requests,
            'time_window': self.time_window,
            'success_count': self.success_count,
            'fail_count': self.fail_count,
            'success_rate': self.success_count / max(self.success_count + self.fail_count, 1)
        }

# ==================== 异步 HTTP 客户端 ====================
class AsyncHTTPClient:
    """异步 HTTP 客户端"""
    
    def __init__(self):
        self.session = None
        self.timeout = aiohttp.ClientTimeout(total=5)
        self.rate_limiter = APIRateLimiter()
        
    async def get_session(self):
        """获取或创建会话"""
        if self.session is None or self.session.closed:
            connector = aiohttp.TCPConnector(
                limit=50,
                limit_per_host=10,
                ttl_dns_cache=300,
                force_close=False,
                enable_cleanup_closed=True,
                ssl=False
            )
            self.session = aiohttp.ClientSession(
                connector=connector,
                timeout=self.timeout,
                headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Accept": "application/json, text/javascript, */*; q=0.01",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                    "Accept-Encoding": "gzip, deflate",
                    "Connection": "keep-alive"
                }
            )
        return self.session
    
    async def close(self):
        """关闭会话"""
        if self.session and not self.session.closed:
            await self.session.close()
    
    async def query_external_api(self, ip: str, ip_type: str) -> Optional[Dict]:
        """查询外部 API"""
        # 检查速率限制
        if not await self.rate_limiter.can_make_request():
            print(f"⏳ API 速率限制，等待中...")
            await asyncio.sleep(1)
        
        session = await self.get_session()
        
        try:
            # 使用 ip-api.com
            url = f"http://ip-api.com/json/{ip}?fields=status,message,country,regionName,city,isp,org,as,query&lang=zh-CN"
            
            async with session.get(url) as response:
                if response.status == 200:
                    text = await response.text()
                    result = json.loads(text)
                    
                    if result.get('status') == 'success':
                        self.rate_limiter.record_success()
                        
                        # 获取网络类型
                        isp = result.get('isp', '')
                        network_type = get_network_type(isp)
                        
                        # 格式化位置信息（清理乱码）
                        country = result.get('country', '')
                        region = result.get('regionName', '')
                        city = result.get('city', '')
                        location = format_location(country, region, city)
                        
                        # 清理ISP信息
                        isp_clean = clean_string_for_excel(isp)
                        
                        return {
                            'success': True,
                            'ip': ip,
                            'original_ip': ip,
                            'country': clean_string_for_excel(country),
                            'region': clean_string_for_excel(region),
                            'city': clean_string_for_excel(city),
                            'isp': isp_clean,
                            'org': clean_string_for_excel(result.get('org', '')),
                            'as': clean_string_for_excel(result.get('as', '')),
                            'location': location,
                            'network_type': network_type,
                            'source': 'ip-api',
                            'is_valid': True,
                            'ip_type': ip_type
                        }
                
                elif response.status == 429:  # 速率限制
                    self.rate_limiter.record_failure()
                    print(f"⚠️ API 返回429，等待5秒")
                    await asyncio.sleep(5)
                    return None
                
                self.rate_limiter.record_failure()
                
        except Exception as e:
            self.rate_limiter.record_failure()
            print(f"❌ API 查询异常: {e}")
        
        return None

# 全局 HTTP 客户端
http_client = AsyncHTTPClient()

# ==================== 工具函数 ====================
def is_ipv4(ip: str) -> bool:
    """检查是否为 IPv4 地址"""
    try:
        parts = ip.split('.')
        if len(parts) != 4:
            return False
        for part in parts:
            if not part.isdigit() or not 0 <= int(part) <= 255:
                return False
        return True
    except:
        return False

def is_ipv6(ip: str) -> bool:
    """检查是否为 IPv6 地址"""
    return ':' in ip and ip.count(':') >= 2

def is_private_ip(ip: str) -> bool:
    """检查是否为私有IP地址"""
    if not ip:
        return False
    
    if is_ipv4(ip):
        parts = ip.split('.')
        first = int(parts[0])
        second = int(parts[1])
        
        if first == 10:
            return True
        if first == 172 and 16 <= second <= 31:
            return True
        if first == 192 and second == 168:
            return True
        if first == 127:
            return True
        if first == 169 and second == 254:
            return True
    
    return False

def normalize_ipv6(ip_str: str) -> str:
    """规范化IPv6地址，处理压缩格式"""
    try:
        ip_obj = ipaddress.IPv6Address(ip_str)
        return str(ip_obj)
    except ipaddress.AddressValueError:
        # 尝试处理压缩格式
        if '::' in ip_str:
            try:
                # 尝试补全双冒号
                parts = ip_str.split(':')
                # 计算需要插入的零的数量
                zero_count = 8 - len([p for p in parts if p])
                
                # 构建新的部分列表
                new_parts = []
                for part in parts:
                    if part == '':
                        # 插入零
                        for _ in range(zero_count):
                            new_parts.append('0')
                        # 跳过后续的空部分
                        while parts and parts[0] == '':
                            parts.pop(0)
                    else:
                        new_parts.append(part)
                
                # 确保有8个部分
                while len(new_parts) < 8:
                    new_parts.append('0')
                
                # 重新组合
                normalized = ':'.join(new_parts)
                ip_obj = ipaddress.IPv6Address(normalized)
                return str(ip_obj)
            except:
                pass
        
        return ip_str

def clean_ip_address(raw_ip: str) -> Tuple[str, str, str]:
    """清洗 IP 地址 - 修复IPv6处理和import问题"""
    if not raw_ip:
        return "", "", ""
    
    original = str(raw_ip).strip()
    
    # 1. 处理逗号分隔的多个IP（取第一个）
    if ',' in original:
        original = original.split(',')[0].strip()
    
    # 2. 去除常见的包裹字符
    cleaned = original.strip()
    
    # 3. 处理URL格式的IPv6
    if cleaned.startswith('[') and cleaned.endswith(']'):
        cleaned = cleaned[1:-1]
    
    # 4. 尝试使用ipaddress库验证IPv4
    try:
        ip_obj = ipaddress.IPv4Address(cleaned)
        return original, str(ip_obj), "ipv4"
    except ipaddress.AddressValueError:
        pass
    
    # 5. 尝试使用ipaddress库验证IPv6
    try:
        ip_obj = ipaddress.IPv6Address(cleaned)
        return original, str(ip_obj), "ipv6"
    except ipaddress.AddressValueError:
        pass
    
    # 6. 尝试处理压缩或不完整的IPv6地址
    if ':' in cleaned and cleaned.count(':') >= 2:
        # 先尝试规范化
        normalized = normalize_ipv6(cleaned)
        try:
            ip_obj = ipaddress.IPv6Address(normalized)
            return original, str(ip_obj), "ipv6"
        except ipaddress.AddressValueError:
            pass

        # 检查是否是压缩的IPv6格式
        parts = cleaned.split(':')
        
        # 如果只有7个部分，可能是压缩的IPv6（需要补全）
        if len(parts) == 7:
            try:
                # 尝试补全为8个部分
                full_parts = parts + ['']
                full_ip = ':'.join(full_parts)
                ip_obj = ipaddress.IPv6Address(full_ip)
                return original, str(ip_obj), "ipv6"
            except:
                pass
        
        # 检查是否是双冒号压缩格式
        if '::' in cleaned:
            try:
                ip_obj = ipaddress.IPv6Address(cleaned)
                return original, str(ip_obj), "ipv6"
            except:
                pass
        
        # 简单的IPv6格式检查
        valid_chars = set('0123456789abcdefABCDEF:')
        if all(char in valid_chars for char in cleaned):
            return original, cleaned, "ipv6"
    
    # 7. IPv4的简单格式检查
    if '.' in cleaned and cleaned.count('.') == 3:
        parts = cleaned.split('.')
        try:
            if len(parts) == 4:
                # 检查每个部分是否为0-255之间的整数
                for part in parts:
                    if not part.isdigit():
                        raise ValueError
                    num = int(part)
                    if num < 0 or num > 255:
                        raise ValueError
                return original, cleaned, "ipv4"
        except ValueError:
            pass
    
    return original, cleaned, "unknown"

# ==================== IP 查询器 ====================
class IPQuery:
    """IP 查询器"""
    
    def __init__(self):
        self.stats = {
            "total": 0,
            "ipv4": 0,
            "ipv6": 0,
            "cache_hits": 0,
            "local_hits": 0,
            "api_calls": 0,
            "api_success": 0,
            "api_fail": 0
        }
    
    async def query_ipv4_local(self, ip: str) -> Optional[Dict]:
        """查询 IPv4 地址（本地库）"""
        try:
            result = ip_library.search(ip)
            if result and result.get('full_location'):
                country = result['country']
                area = result['area']
                full_location = result['full_location']
                
                # 解析位置信息
                region = ""
                city = ""
                isp = ""
                
                if country:
                    # 解析省份
                    if '省' in country:
                        parts = country.split('省', 1)
                        region = parts[0] + '省'
                        remaining = parts[1] if len(parts) > 1 else ""
                        if '市' in remaining:
                            city = remaining.split('市')[0] + '市'
                    elif '市' in country:
                        city = country.split('市')[0] + '市'
                        region = city
                    elif '自治区' in country:
                        region = country.split('自治区')[0] + '自治区'
                    else:
                        region = country
                
                # 解析ISP
                isp_keywords = ['电信', '联通', '移动', '广电', '教育网', '铁通', '长城宽带', '电信通']
                for keyword in isp_keywords:
                    if keyword in area:
                        isp = keyword
                        break
                
                # 判断是否为中国
                is_china = any(x in full_location for x in ['中国', '北京', '上海', '广东', '江苏', '浙江', 
                                                          '山东', '河南', '河北', '湖南', '湖北', '四川'])
                
                # 获取网络类型
                network_type = get_network_type(isp)
                
                # 格式化位置信息（清理乱码）
                location = format_location(
                    '中国' if is_china else country,
                    region,
                    city
                )
                
                # 清理所有字符串字段
                country_clean = clean_string_for_excel('中国' if is_china else country)
                region_clean = clean_string_for_excel(region)
                city_clean = clean_string_for_excel(city)
                isp_clean = clean_string_for_excel(isp)
                location_clean = clean_string_for_excel(location)
                
                return {
                    'success': True,
                    'ip': ip,
                    'country': country_clean,
                    'region': region_clean,
                    'city': city_clean,
                    'isp': isp_clean,
                    'location': location_clean,
                    'network_type': network_type,
                    'source': 'qqwry',
                    'is_valid': True,
                    'ip_type': 'ipv4'
                }
        except Exception as e:
            print(f"本地查询错误: {e}")
        
        return None
    
    async def query_ipv6_api(self, ip: str) -> Optional[Dict]:
        """查询 IPv6 地址（API）"""
        self.stats["api_calls"] += 1
        
        result = await http_client.query_external_api(ip, "ipv6")
        if result:
            self.stats["api_success"] += 1
        else:
            self.stats["api_fail"] += 1
        
        return result

# 全局查询器实例
ip_query = IPQuery()

# ==================== 批量查询处理器 ====================
class BatchProcessor:
    """批量查询处理器"""
    
    def __init__(self):
        self.ipv4_semaphore = asyncio.Semaphore(WORKER_COUNT)
        self.ipv6_semaphore = asyncio.Semaphore(API_WORKER_COUNT)
    
    async def process_batch(self, ips: List[str]) -> Dict:
        """处理批量查询"""
        batch_start = time.time()
        
        # 1. 分类 IP 地址
        ipv4_list = []
        ipv6_list = []
        unknown_list = []
        ip_mapping = {}
        
        for ip in ips[:2000]:  # 限制最多2000个
            original, cleaned, ip_type = clean_ip_address(ip)
            ip_mapping[original] = cleaned
            
            if ip_type == "ipv4":
                ipv4_list.append((original, cleaned))
            elif ip_type == "ipv6":
                ipv6_list.append((original, cleaned))
            else:
                unknown_list.append((original, cleaned))
        
        total_count = len(ipv4_list) + len(ipv6_list) + len(unknown_list)
        print(f"📦 批量查询: {total_count} 个IP")
        print(f"  📍 IPv4: {len(ipv4_list)} 个")
        print(f"  🌐 IPv6: {len(ipv6_list)} 个")
        
        # 2. 创建查询任务
        ipv4_tasks = [self._process_ipv4(original, cleaned) for original, cleaned in ipv4_list]
        ipv6_tasks = [self._process_ipv6(original, cleaned) for original, cleaned in ipv6_list]
        unknown_tasks = [self._process_unknown(original, cleaned) for original, cleaned in unknown_list]
        
        all_tasks = ipv4_tasks + ipv6_tasks + unknown_tasks
        results = []
        completed = 0
        
        # 3. 并行处理
        for future in asyncio.as_completed(all_tasks):
            try:
                result = await future
                results.append(result)
                completed += 1
                
                # 进度显示
                if completed % 100 == 0 or completed == len(all_tasks):
                    elapsed = time.time() - batch_start
                    qps = completed / max(elapsed, 0.001)
                    print(f"📊 进度: {completed}/{len(all_tasks)} ({qps:.0f}个/秒)")
            
            except Exception as e:
                print(f"查询异常: {e}")
                results.append({
                    'success': False,
                    'original_ip': 'unknown',
                    'ip': 'unknown',
                    'error': f'查询异常: {str(e)[:50]}'
                })
                completed += 1
        
        # 4. 统计
        batch_time = time.time() - batch_start
        qps = len(results) / max(batch_time, 0.001)
        
        # 更新统计
        ip_query.stats["total"] += total_count
        ip_query.stats["ipv4"] += len(ipv4_list)
        ip_query.stats["ipv6"] += len(ipv6_list)
        
        return {
            'success': True,
            'total': len(results),
            'ipv4_count': len(ipv4_list),
            'ipv6_count': len(ipv6_list),
            'batch_time': batch_time,
            'queries_per_second': qps,
            'results': results
        }
    
    async def _process_ipv4(self, original: str, cleaned: str) -> Dict:
        """处理 IPv4 地址"""
        async with self.ipv4_semaphore:
            start_time = time.time()
            
            # 1. 检查缓存
            cache_key = f"ipv4:{cleaned}"
            cached = await cache_manager.get(cache_key)
            if cached:
                ip_query.stats["cache_hits"] += 1
                result = cached["data"].copy()
                result['processing_time'] = time.time() - start_time
                result['cached'] = True
                return result
            
            # 2. 检查私有IP
            if is_private_ip(cleaned):
                result = {
                    'success': True,
                    'original_ip': original,
                    'cleaned_ip': cleaned,
                    'ip': cleaned,
                    'country': '内网地址',
                    'region': '内网地址',
                    'city': '内网地址',
                    'isp': '内网',
                    'location': '内网地址',
                    'network_type': '内网',
                    'source': 'system',
                    'processing_time': time.time() - start_time,
                    'is_valid': True,
                    'ip_type': 'ipv4'
                }
                await cache_manager.set(cache_key, result, ttl=86400)
                return result
            
            # 3. 本地库查询
            local_result = await ip_query.query_ipv4_local(cleaned)
            if local_result:
                ip_query.stats["local_hits"] += 1
                local_result['processing_time'] = time.time() - start_time
                await cache_manager.set(cache_key, local_result, ttl=86400)
                return local_result
            
            # 4. 外部API（备用）
            api_result = await http_client.query_external_api(cleaned, "ipv4")
            if api_result:
                api_result['processing_time'] = time.time() - start_time
                await cache_manager.set(cache_key, api_result, ttl=3600)
                return api_result
            
            # 5. 查询失败
            return {
                'success': False,
                'original_ip': original,
                'cleaned_ip': cleaned,
                'ip': cleaned,
                'error': '查询失败',
                'location': '查询失败',
                'network_type': '未知',
                'processing_time': time.time() - start_time,
                'is_valid': True,
                'ip_type': 'ipv4'
            }
    
    async def _process_ipv6(self, original: str, cleaned: str) -> Dict:
        """处理 IPv6 地址"""
        async with self.ipv6_semaphore:
            start_time = time.time()
            
            # 1. 检查缓存
            cache_key = f"ipv6:{cleaned}"
            cached = await cache_manager.get(cache_key)
            if cached:
                ip_query.stats["cache_hits"] += 1
                result = cached["data"].copy()
                result['processing_time'] = time.time() - start_time
                result['cached'] = True
                return result
            
            # 2. API查询
            api_result = await ip_query.query_ipv6_api(cleaned)
            if api_result:
                api_result['processing_time'] = time.time() - start_time
                await cache_manager.set(cache_key, api_result, ttl=1800)
                return api_result
            
            # 3. 查询失败
            return {
                'success': False,
                'original_ip': original,
                'cleaned_ip': cleaned,
                'ip': cleaned,
                'error': 'IPv6查询失败',
                'location': '查询失败',
                'network_type': '未知',
                'processing_time': time.time() - start_time,
                'is_valid': True,
                'ip_type': 'ipv6'
            }
    
    async def _process_unknown(self, original: str, cleaned: str) -> Dict:
        """处理未知类型"""
        start_time = time.time()
        
        # 再次尝试清理和识别
        original2, cleaned2, ip_type = clean_ip_address(cleaned)
        
        if ip_type == "ipv4":
            return await self._process_ipv4(original, cleaned2)
        
        if ip_type == "ipv6":
            return await self._process_ipv6(original, cleaned2)
        
        # 无效格式
        return {
            'success': False,
            'original_ip': original,
            'cleaned_ip': cleaned,
            'ip': cleaned,
            'error': '无效的IP地址格式',
            'location': '无效IP地址',
            'network_type': '无效',
            'processing_time': time.time() - start_time,
            'is_valid': False,
            'ip_type': 'unknown'
        }

# 全局批量处理器
batch_processor = BatchProcessor()

# ==================== Web 路由 ====================
async def handle_query(request: web.Request) -> web.Response:
    """处理单个查询"""
    ip = request.query.get('ip', '').strip()
    if not ip:
        return web.json_response({
            'success': False,
            'error': '请输入 IP 地址'
        }, status=400)
    
    original, cleaned, ip_type = clean_ip_address(ip)
    
    if ip_type == "ipv4":
        result = await batch_processor._process_ipv4(original, cleaned)
    elif ip_type == "ipv6":
        result = await batch_processor._process_ipv6(original, cleaned)
    else:
        result = await batch_processor._process_unknown(original, cleaned)
    
    return web.json_response(result, headers={'Access-Control-Allow-Origin': '*'})

async def handle_batch_query(request: web.Request) -> web.Response:
    """处理批量查询"""
    try:
        if request.can_read_body:
            data = await request.json()
            ips = data.get('ips', [])
        else:
            return web.json_response({
                'success': False,
                'error': '需要JSON请求体'
            }, status=400)
        
        if not isinstance(ips, list):
            return web.json_response({
                'success': False,
                'error': 'ips 必须为数组'
            }, status=400)
        
        if len(ips) > 2000:
            return web.json_response({
                'success': False,
                'error': '单次批量查询不能超过 2000 条'
            }, status=400)
        
        result = await batch_processor.process_batch(ips)
        return web.json_response(result, headers={'Access-Control-Allow-Origin': '*'})
        
    except json.JSONDecodeError:
        return web.json_response({
            'success': False,
            'error': 'JSON 格式错误'
        }, status=400)
    except Exception as e:
        print(f"批量查询异常: {e}")
        return web.json_response({
            'success': False,
            'error': f'服务器内部错误: {str(e)[:100]}'
        }, status=500)

async def handle_status(request: web.Request) -> web.Response:
    """获取服务器状态"""
    cache_stats = cache_manager.stats()
    api_stats = http_client.rate_limiter.get_stats()
    
    return web.json_response({
        'status': 'running',
        'server_time': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'performance': {
            'cache': cache_stats,
            'ipv4_concurrent': WORKER_COUNT,
            'ipv6_concurrent': API_WORKER_COUNT,
            'total_queries': ip_query.stats["total"],
            'cache_hit_rate': f"{cache_stats['hit_rate']*100:.1f}%",
            'local_hit_rate': f"{ip_query.stats['local_hits'] / max(ip_query.stats['ipv4'], 1) * 100:.1f}%"
        },
        'api_status': api_stats,
        'query_stats': ip_query.stats,
        'system': {
            'platform': sys.platform,
            'python_version': sys.version.split()[0]
        }
    }, headers={'Access-Control-Allow-Origin': '*'})

async def handle_clear_cache(request: web.Request) -> web.Response:
    """清空缓存"""
    await cache_manager.clear()
    return web.json_response({
        'success': True,
        'message': '缓存已清空'
    }, headers={'Access-Control-Allow-Origin': '*'})

async def handle_index(request: web.Request) -> web.Response:
    """首页"""
    html = '''
    <!DOCTYPE html>
    <html>
    <head>
        <title>🚀 高性能异步 IP 查询服务器</title>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            body { 
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; 
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                color: #333;
                margin: 0;
                padding: 20px;
                min-height: 100vh;
            }
            .container {
                max-width: 1200px;
                margin: 0 auto;
                background: rgba(255, 255, 255, 0.98);
                border-radius: 20px;
                box-shadow: 0 20px 60px rgba(0, 0, 0, 0.3);
                overflow: hidden;
            }
            header {
                background: linear-gradient(to right, #4f46e5, #7c3aed);
                color: white;
                padding: 40px;
                text-align: center;
            }
            h1 { 
                font-size: 2.5em; 
                margin-bottom: 10px;
            }
            .subtitle {
                font-size: 1.2em;
                opacity: 0.9;
                margin-bottom: 20px;
            }
            .stats-grid {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
                gap: 20px;
                padding: 30px;
            }
            .stat-card {
                background: white;
                border-radius: 10px;
                padding: 20px;
                box-shadow: 0 5px 15px rgba(0, 0, 0, 0.1);
                border-left: 4px solid #4f46e5;
            }
            .stat-card h3 {
                color: #4f46e5;
                margin-bottom: 10px;
            }
            .api-section {
                padding: 30px;
                background: #f8fafc;
                border-top: 1px solid #e5e7eb;
            }
            .endpoint {
                background: white;
                border-radius: 8px;
                padding: 20px;
                margin-bottom: 15px;
                border-left: 4px solid #10b981;
            }
            .method {
                display: inline-block;
                padding: 4px 12px;
                background: #10b981;
                color: white;
                border-radius: 4px;
                font-weight: bold;
                margin-right: 10px;
            }
            .actions {
                padding: 30px;
                text-align: center;
                background: white;
                border-top: 1px solid #eee;
            }
            .btn {
                display: inline-block;
                padding: 12px 30px;
                background: #4f46e5;
                color: white;
                text-decoration: none;
                border-radius: 6px;
                font-weight: bold;
                margin: 0 10px;
                border: none;
                cursor: pointer;
                font-size: 16px;
            }
            .btn:hover {
                background: #3a31d4;
            }
            footer {
                text-align: center;
                padding: 20px;
                color: #666;
                border-top: 1px solid #eee;
            }
            .highlight {
                background: #f0f9ff;
                padding: 20px;
                border-radius: 10px;
                margin: 20px 0;
                border-left: 4px solid #3b82f6;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <header>
                <h1>🚀 高性能异步 IP 查询服务器</h1>
                <p class="subtitle">非内存加载优化版 - IPv4高并发 + IPv6智能限流</p>
            </header>
            
            <div class="highlight">
                <h3>🎯 性能优化特性</h3>
                <ul>
                    <li><strong>内存映射文件</strong>: 无需全量加载，启动快，查询速度快</li>
                    <li><strong>智能IP分类</strong>: IPv4(200并发) vs IPv6(5并发)</li>
                    <li><strong>二级索引</strong>: 快速二分查找，避免全表扫描</li>
                    <li><strong>大容量缓存</strong>: 50,000条缓存，高命中率</li>
                </ul>
            </div>
            
            <div class="stats-grid" id="stats">
                <div class="stat-card">
                    <h3>📊 查询统计</h3>
                    <div class="stat-value" id="totalQueries">0</div>
                    <div class="stat-label">总查询数</div>
                </div>
                <div class="stat-card">
                    <h3>⚡ 实时速度</h3>
                    <div class="stat-value" id="qps">0</div>
                    <div class="stat-label">查询/秒</div>
                </div>
                <div class="stat-card">
                    <h3>💾 缓存状态</h3>
                    <div class="stat-value" id="cacheSize">0</div>
                    <div class="stat-label">缓存条目</div>
                </div>
                <div class="stat-card">
                    <h3>🎯 命中率</h3>
                    <div class="stat-value" id="hitRate">0%</div>
                    <div class="stat-label">缓存命中率</div>
                </div>
            </div>
            
            <div class="api-section">
                <h2 style="margin-bottom: 20px;">🛠️ API 接口</h2>
                
                <div class="endpoint">
                    <div class="method">GET</div>
                    <h3>查询单个 IP 地址</h3>
                    <p><code>/api/query?ip=IP地址</code></p>
                    <p><small>IPv4响应时间 &lt; 50ms</small></p>
                </div>
                
                <div class="endpoint">
                    <div class="method">POST</div>
                    <h3>批量查询 IP 地址</h3>
                    <p><code>/api/query_batch</code></p>
                    <p>请求体: <code>{"ips": ["IP地址1", "IP地址2"]}</code></p>
                    <p><small>支持最多 2000 条，IPv4高并发，IPv6限流</small></p>
                </div>
                
                <div class="endpoint">
                    <div class="method">GET</div>
                    <h3>服务器状态</h3>
                    <p><code>/api/status</code></p>
                </div>
                
                <div class="endpoint">
                    <div class="method">POST</div>
                    <h3>清空缓存</h3>
                    <p><code>/api/clear_cache</code></p>
                </div>
            </div>
            
            <div class="actions">
                <a href="/api/status" class="btn" target="_blank">查看状态</a>
                <button onclick="clearCache()" class="btn">清空缓存</button>
                <button onclick="testPerformance()" class="btn">测试性能</button>
            </div>
            
            <footer>
                <p>© 2024 高性能 IP 查询系统 - 非内存加载优化版</p>
                <p>🚀 内存映射文件 🌐 智能并发控制</p>
            </footer>
        </div>
        
        <script>
            async function updateStats() {
                try {
                    const response = await fetch('/api/status');
                    const data = await response.json();
                    
                    document.getElementById('totalQueries').textContent = 
                        data.query_stats?.total || 0;
                    document.getElementById('cacheSize').textContent = 
                        data.performance?.cache?.memory_size || 0;
                    
                    if (data.performance?.cache?.hit_rate) {
                        const hitRate = data.performance.cache.hit_rate;
                        document.getElementById('hitRate').textContent = 
                            (hitRate * 100).toFixed(1) + '%';
                    }
                    
                    // 估算QPS
                    if (data.query_stats?.total > 100) {
                        const qps = data.query_stats.total / 60; // 假设每分钟查询
                        document.getElementById('qps').textContent = 
                            Math.round(qps) + ' 个/秒';
                    }
                    
                } catch (error) {
                    console.error('获取状态失败:', error);
                }
            }
            
            async function clearCache() {
                try {
                    const response = await fetch('/api/clear_cache', {
                        method: 'POST'
                    });
                    const data = await response.json();
                    if (data.success) {
                        alert('✅ 缓存已清空！');
                        updateStats();
                    }
                } catch (error) {
                    alert('清空缓存失败: ' + error.message);
                }
            }
            
            async function testPerformance() {
                try {
                    // 生成测试IP列表
                    const testIps = [];
                    for (let i = 0; i < 100; i++) {
                        testIps.push(`8.8.${Math.floor(Math.random() * 255)}.${Math.floor(Math.random() * 255)}`);
                    }
                    
                    const start = Date.now();
                    const response = await fetch('/api/query_batch', {
                        method: 'POST',
                        headers: {'Content-Type': 'application/json'},
                        body: JSON.stringify({ips: testIps})
                    });
                    
                    const data = await response.json();
                    const elapsed = (Date.now() - start) / 1000;
                    alert(`测试完成！\n耗时: ${elapsed.toFixed(2)}秒\n速度: ${data.queries_per_second.toFixed(0)}个/秒`);
                    
                } catch (error) {
                    alert('性能测试失败: ' + error.message);
                }
            }
            
            updateStats();
            setInterval(updateStats, 3000);
        </script>
    </body>
    </html>
    '''
    return web.Response(text=html, content_type='text/html; charset=utf-8')

# ==================== 中间件 ====================
@web.middleware
async def cors_middleware(request: web.Request, handler):
    """CORS 中间件"""
    if request.method == 'OPTIONS':
        response = web.Response()
    else:
        response = await handler(request)
    
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, *'
    return response

# ==================== 创建应用 ====================
async def create_app():
    """创建并配置 aiohttp 应用"""
    app = web.Application()
    
    app.middlewares.append(cors_middleware)
    
    app.router.add_get('/', handle_index)
    app.router.add_get('/api/query', handle_query)
    app.router.add_post('/api/query_batch', handle_batch_query)
    app.router.add_get('/api/status', handle_status)
    app.router.add_post('/api/clear_cache', handle_clear_cache)
    
    return app

# ==================== 主函数 ====================
async def main():
    """主异步函数"""
    if not os.path.exists(QQWRY_PATH):
        print(f"❌ 错误: IP 库文件不存在: {QQWRY_PATH}")
        return
    
    app = await create_app()
    
    runner = web.AppRunner(app)
    await runner.setup()
    
    site = web.TCPSite(runner, '0.0.0.0', PORT)
    await site.start()
    
    print(f"""
🎉 服务器启动成功！

📍 本地访问: http://localhost:{PORT}
🌐 网络访问: http://[你的IP地址]:{PORT}

🎯 性能配置:
   📍 IPv4并发数: {WORKER_COUNT}
   🌐 IPv6并发数: {API_WORKER_COUNT}
   💾 缓存容量: {CACHE_SIZE:,}
   🛡️  API限制: 30次/70秒

🚀 查询策略:
   1. IPv4 → 内存映射文件查询 (快速)
   2. IPv6 → 智能API限流查询
   3. 缓存优先 → 高命中率
   4. 私有IP → 直接返回

✅ 新增功能:
   1. 解决地理位置乱码问题
   2. 自动判断网络类型（家庭宽带/数据流量）
   3. 合并地理位置信息，删除重复列

📋 可用接口:
   GET  /api/query?ip=IP地址     查询单个IP
   POST /api/query_batch         批量查询IP (2000条)
   GET  /api/status              服务器状态
   POST /api/clear_cache         清空缓存

🔄 服务器正在运行...
按 Ctrl+C 停止服务器
    """)
    
    try:
        await asyncio.Future()
    except asyncio.CancelledError:
        print("\n🔄 收到停止信号，正在关闭服务器...")
    finally:
        await http_client.close()
        ip_library.close()
        await runner.cleanup()
        print("✅ 服务器已正常关闭")

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n👋 手动中断，程序退出")