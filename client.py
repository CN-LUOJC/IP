# client_ip_final.py - IP地址查询客户端
import requests
import pandas as pd
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import re
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from docx import Document
import json
import time
import queue
import sys
import socket
import ipaddress
from urllib.parse import urlparse

# ==================== 配置 ====================
SERVER_URL = "http://127.0.0.1:5003"  # IP查询服务器地址
MAX_WORKERS = 15  # 客户端并发数
BATCH_SIZE = 100  # 每次批量发送的数量

# ==================== 局域网检测工具 ====================
def is_same_lan(server_url):
    """检测客户端和服务器是否在同一局域网"""
    try:
        parsed_url = urlparse(server_url)
        server_hostname = parsed_url.hostname
        
        # 如果是localhost或127.0.0.1，直接允许
        if server_hostname in ['localhost', '127.0.0.1']:
            return True, "本地连接"
        
        # 解析服务器主机名
        try:
            server_ip = socket.gethostbyname(server_hostname)
        except socket.gaierror:
            return False, "无法解析服务器地址"
        
        # 检查是否为内网地址
        def is_private_ip(ip):
            try:
                return ipaddress.ip_address(ip).is_private
            except:
                return False
        
        # 检查服务器IP是否是内网地址
        if not is_private_ip(server_ip):
            return False, f"服务器IP {server_ip} 不是内网地址"
        
        # 获取本机IP地址列表
        local_ips = []
        try:
            # 尝试连接一个外部地址来获取本机IP
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
            s.close()
            local_ips.append(local_ip)
        except:
            # 如果上述方法失败，获取所有网络接口的IP
            hostname = socket.gethostname()
            local_ips = socket.gethostbyname_ex(hostname)[2]
        
        # 检查是否在同一子网（比较IP前三个部分）
        for local_ip in local_ips:
            if is_private_ip(local_ip):
                local_parts = local_ip.split('.')[:3]
                server_parts = server_ip.split('.')[:3]
                
                if local_parts == server_parts:
                    return True, f"同一局域网 ({local_ip} -> {server_ip})"
        
        return False, f"不在同一局域网\n本机IP: {', '.join(local_ips)}\n服务器IP: {server_ip}"
        
    except Exception as e:
        return False, f"网络检测失败: {str(e)}"

# ==================== 核心工具 ====================
def clean_ip_address(raw_ip):
    """快速清洗IP地址 - 返回原始和清洗后"""
    if not raw_ip:
        return "", ""
    
    original = str(raw_ip).strip()
    
    # IPv4地址验证和清洗
    ipv4_pattern = r'\b(?:\d{1,3}\.){3}\d{1,3}\b'
    match = re.search(ipv4_pattern, original)
    if match:
        cleaned = match.group()
        # 验证每个部分在0-255之间
        parts = cleaned.split('.')
        if all(0 <= int(part) <= 255 for part in parts):
            return original, cleaned
    
    # 尝试提取可能的IP
    cleaned = re.sub(r'[^\d.]', '', original)
    return original, cleaned

def test_server_connection():
    """测试服务器连接（带超时）"""
    try:
        start = time.time()
        response = requests.get(f"{SERVER_URL}/api/status", timeout=3)
        elapsed = time.time() - start
        
        if response.status_code == 200:
            data = response.json()
            return True, {
                'response_time': elapsed,
                'message': f'连接正常 ({elapsed*1000:.1f}ms)',
                'server_info': data
            }
        return False, {'error': '服务器连接失败，请联系开发人员', 'response_time': elapsed}
    except requests.exceptions.Timeout:
        return False, {'error': '连接超时，请检查网络连接', 'response_time': 3.0}
    except requests.exceptions.ConnectionError:
        return False, {'error': '无法连接到服务器，请检查服务器地址和网络', 'response_time': 0}
    except Exception:
        return False, {'error': '服务器连接失败，请联系开发人员', 'response_time': 0}

# ==================== 批量查询优化 ====================
class BatchQueryManager:
    """批量查询管理器"""
    
    def __init__(self, server_url, max_workers=10, batch_size=100):
        self.server_url = server_url
        self.max_workers = max_workers
        self.batch_size = batch_size
        self.results_queue = queue.Queue()
        self.progress_queue = queue.Queue()
        self.stop_event = threading.Event()
    
    def query_batch(self, ips):
        """批量查询（分批次发送）"""
        total_ips = len(ips)
        results = []
        processed = 0
        
        # 分批处理
        for i in range(0, total_ips, self.batch_size):
            if self.stop_event.is_set():
                break
                
            batch = ips[i:i + self.batch_size]
            batch_num = i // self.batch_size + 1
            total_batches = (total_ips + self.batch_size - 1) // self.batch_size
            
            try:
                # 发送批量请求
                response = requests.post(
                    f"{self.server_url}/api/query_batch",
                    json={'ips': batch},
                    timeout=30
                )
                
                if response.status_code == 200:
                    data = response.json()
                    if data.get('success'):
                        results.extend(data.get('results', []))
                        processed += len(batch)
                        
                        # 更新进度
                        self.progress_queue.put({
                            'processed': processed,
                            'total': total_ips,
                            'batch': batch_num,
                            'total_batches': total_batches,
                            'batch_time': data.get('batch_time', 0)
                        })
                    else:
                        # 批量查询失败，回退到单条查询
                        self._fallback_single_query(batch, results, processed, total_ips)
                        processed += len(batch)
                else:
                    self._fallback_single_query(batch, results, processed, total_ips)
                    processed += len(batch)
                    
            except Exception as e:
                self._fallback_single_query(batch, results, processed, total_ips)
                processed += len(batch)
        
        return results
    
    def _fallback_single_query(self, ips, results, processed, total):
        """回退到单条查询"""
        def single_task(ip):
            try:
                response = requests.get(
                    f"{self.server_url}/api/query",
                    params={'ip': ip},
                    timeout=5
                )
                if response.status_code == 200:
                    return response.json()
                return {
                    'success': False, 
                    'original_ip': ip,
                    'ip': ip, 
                    'error': '查询失败',
                    'country': '查询失败'
                }
            except:
                return {
                    'success': False, 
                    'original_ip': ip,
                    'ip': ip, 
                    'error': '请求失败',
                    'country': '连接失败'
                }
        
        # 使用线程池并发单条查询
        with ThreadPoolExecutor(max_workers=min(len(ips), 10)) as executor:
            futures = {executor.submit(single_task, ip): ip for ip in ips}
            for future in as_completed(futures):
                result = future.result()
                results.append(result)
                processed += 1
                self.progress_queue.put({
                    'processed': processed,
                    'total': total,
                    'batch': 0,
                    'total_batches': 0,
                    'batch_time': 0
                })
    
    def stop(self):
        """停止查询"""
        self.stop_event.set()

# ==================== 文件读取优化 ====================
def read_ip_addresses_fast(file_path):
    """快速读取IP地址文件 - 保留原始输入"""
    ips = []
    
    if file_path.endswith('.txt'):
        with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                line = line.strip()
                if line:  # 非空行
                    ips.append(line)
    
    elif file_path.endswith('.csv'):
        try:
            # 使用pandas快速读取
            df = pd.read_csv(file_path, header=None, dtype=str, low_memory=False)
            for val in df.iloc[:, 0]:
                if pd.notna(val):
                    ips.append(str(val).strip())
        except:
            # 回退到逐行读取
            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                for line in f:
                    line = line.strip()
                    if line:
                        ips.append(line)
    
    elif file_path.endswith('.docx'):
        doc = Document(file_path)
        for para in doc.paragraphs:
            # 查找所有可能的IP地址模式
            found = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", para.text)
            for ip in found:
                if ip:
                    ips.append(ip)
    
    return ips

# ==================== GUI应用 ====================
class IPQueryApp:
    def __init__(self, root):
        self.root = root
        self.root.title(f"IP地址查询客户端")
        self.root.geometry("1100x750")
        
        # 初始化变量
        self.query_manager = None
        self.query_thread = None
        self.results = []
        self.total_ips = 0
        self.server_connected = False
        
        # 设置UI
        self.setup_ui()
        
        # 启动后异步检查服务器状态
        self.root.after(1000, self.async_check_connection)
    
    def setup_ui(self):
        """设置用户界面"""
        # 服务器状态栏
        self.server_frame = tk.Frame(self.root, bg="#e6f7ff", height=60)
        self.server_frame.pack(fill="x", pady=(0, 10))
        self.server_frame.pack_propagate(False)
        
        self.server_label = tk.Label(
            self.server_frame, 
            text="正在检测服务器状态...",
            bg="#e6f7ff",
            font=("微软雅黑", 10, "bold")
        )
        self.server_label.pack(side="left", padx=20, pady=10)
        
        self.status_btn = tk.Button(
            self.server_frame,
            text="检测连接",
            command=self.check_server_manual,
            bg="#3498db",
            fg="white"
        )
        self.status_btn.pack(side="right", padx=20)
        
        # 输入区域
        input_frame = tk.LabelFrame(self.root, text="输入IP地址", padx=15, pady=15)
        input_frame.pack(fill="x", padx=20, pady=(0, 10))
        
        tk.Label(input_frame, text="直接输入（每行一个，支持无效格式）:").pack(anchor="w", pady=(0, 5))
        
        self.text_input = tk.Text(input_frame, height=6, font=("Consolas", 10))
        self.text_input.pack(fill="x", pady=5)
        
        # 文件选择
        file_frame = tk.Frame(input_frame)
        file_frame.pack(fill="x", pady=10)
        
        tk.Button(file_frame, text="📁 选择文件", command=self.select_file,
                 bg="#27ae60", fg="white").pack(side="left")
        
        self.file_label = tk.Label(file_frame, text="未选择文件", fg="#666")
        self.file_label.pack(side="left", padx=20)
        
        # 按钮区域
        btn_frame = tk.Frame(self.root)
        btn_frame.pack(fill="x", padx=20, pady=10)
        
        self.query_btn = tk.Button(
            btn_frame, text="🚀 开始查询", 
            command=self.start_query,
            bg="#3498db", fg="white",
            font=("微软雅黑", 11, "bold"),
            height=2, width=15
        )
        self.query_btn.pack(side="left", padx=5)
        self.query_btn.config(state="disabled")  # 初始状态禁用
        
        tk.Button(
            btn_frame, text="📤 导出结果",
            command=self.export_results,
            bg="#e67e22", fg="white",
            height=2, width=12
        ).pack(side="left", padx=5)
        
        tk.Button(
            btn_frame, text="🗑️ 清空",
            command=self.clear_all,
            bg="#e74c3c", fg="white",
            height=2, width=12
        ).pack(side="left", padx=5)
        
        # 进度区域
        progress_frame = tk.LabelFrame(self.root, text="查询进度", padx=15, pady=15)
        progress_frame.pack(fill="x", padx=20, pady=(0, 10))
        
        self.progress_var = tk.DoubleVar()
        self.progress_bar = ttk.Progressbar(
            progress_frame, 
            variable=self.progress_var,
            length=400,
            mode='determinate'
        )
        self.progress_bar.pack(fill="x", pady=5)
        
        self.progress_text = tk.Label(
            progress_frame,
            text="等待服务器连接...",
            font=("微软雅黑", 9)
        )
        self.progress_text.pack()
        
        self.speed_label = tk.Label(
            progress_frame,
            text="",
            fg="#666",
            font=("微软雅黑", 8)
        )
        self.speed_label.pack()
        
        # 结果表格
        result_frame = tk.LabelFrame(self.root, text="查询结果", padx=15, pady=15)
        result_frame.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        
        # 创建表格和滚动条
        tree_frame = tk.Frame(result_frame)
        tree_frame.pack(fill="both", expand=True)
        
        # 表格列定义
        columns = ("IP地址", "地理位置", "国家", "地区", "城市", "ISP")
        self.tree = ttk.Treeview(
            tree_frame,
            columns=columns,
            show="headings",
            height=18
        )
        
        # 设置列宽度
        col_widths = [120, 200, 100, 100, 100, 150]
        for idx, col in enumerate(columns):
            self.tree.heading(col, text=col)
            self.tree.column(col, width=col_widths[idx])
        
        # 滚动条
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)
        
        # 底部状态栏
        self.bottom_frame = tk.Frame(self.root, bg="#f0f0f0", height=30)
        self.bottom_frame.pack(side="bottom", fill="x")
        self.bottom_frame.pack_propagate(False)
        
        self.bottom_label = tk.Label(
            self.bottom_frame,
            text="客户端已启动，正在检测服务器...",
            bg="#f0f0f0",
            anchor="w"
        )
        self.bottom_label.pack(fill="x", padx=10, pady=5)
    
    def async_check_connection(self):
        """异步检查连接，不阻止UI显示"""
        def check():
            # 检查局域网
            lan_ok, lan_message = is_same_lan(SERVER_URL)
            
            if lan_ok:
                # 局域网检查通过，检查服务器连接
                server_ok, server_info = test_server_connection()
                
                if server_ok:
                    self.root.after(0, lambda: self._handle_check_success(server_info))
                else:
                    self.root.after(0, lambda: self._handle_check_failure_async(
                        f"服务器未启动或连接失败\n\n请确保:\n1. 服务器已启动\n2. 地址正确: {SERVER_URL}\n3. 联系开发人员"
                    ))
            else:
                # 局域网检查失败
                self.root.after(0, lambda: self._handle_check_failure_async(
                    f"网络环境异常\n{lan_message}\n\n请确保:\n1. 连接同一WiFi\n2. 服务器地址: {SERVER_URL}"
                ))
        
        threading.Thread(target=check, daemon=True).start()
    
    def _handle_check_success(self, info):
        """处理检查成功"""
        self.server_connected = True
        self.server_label.config(
            text=f"✓ 服务器连接正常 | {info.get('message', '')}",
            fg="#27ae60"
        )
        self.query_btn.config(state="normal")
        self.status_btn.config(state="normal", text="重新检测")
        self.bottom_label.config(text="服务器连接正常，可以开始查询")
        self.progress_text.config(text="准备就绪")
    
    def _handle_check_failure_async(self, error_msg):
        """处理异步检查失败"""
        self.server_connected = False
        self.server_label.config(
            text=f"✗ 服务器连接异常",
            fg="#e74c3c"
        )
        self.query_btn.config(state="disabled")
        self.status_btn.config(state="normal", text="检测连接")
        self.bottom_label.config(text="服务器连接异常，无法查询")
        self.progress_text.config(text="等待服务器连接...")
    
    def check_server_manual(self):
        """用户手动检查服务器状态"""
        def check():
            self.status_btn.config(state="disabled", text="检测中...")
            
            # 检查局域网
            lan_ok, lan_message = is_same_lan(SERVER_URL)
            
            if not lan_ok:
                self.root.after(0, lambda: self._show_check_failure_dialog(
                    f"网络环境异常\n{lan_message}\n\n请确保:\n1. 连接同一WiFi\n2. 服务器地址: {SERVER_URL}"
                ))
                self.status_btn.config(state="normal", text="检测连接")
                return
            
            # 检查服务器连接
            server_ok, server_info = test_server_connection()
            
            if server_ok:
                self.root.after(0, lambda: self._handle_check_success(server_info))
                messagebox.showinfo("连接成功", "服务器连接正常，可以开始查询")
            else:
                self.root.after(0, lambda: self._show_check_failure_dialog(
                    f"无法连接到服务器\n\n请联系开发人员"
                ))
                self.status_btn.config(state="normal", text="检测连接")
        
        threading.Thread(target=check, daemon=True).start()
    
    def _show_check_failure_dialog(self, error_msg):
        """显示检查失败的对话框"""
        self.server_connected = False
        self.server_label.config(text=f"✗ 服务器连接异常", fg="#e74c3c")
        self.query_btn.config(state="disabled")
        self.bottom_label.config(text="服务器连接异常，请重新检测")
        messagebox.showwarning("连接失败", error_msg)
    
    def select_file(self):
        """选择文件"""
        file_path = filedialog.askopenfilename(
            title="选择文件",
            filetypes=[
                ("支持的文件", "*.txt *.csv *.docx"),
                ("文本文件", "*.txt"),
                ("CSV文件", "*.csv"),
                ("Word文档", "*.docx")
            ]
        )
        if file_path:
            self.file_label.config(text=file_path.split("/")[-1])
            self.current_file = file_path
    
    def get_ips(self):
        """获取所有IP地址（保留原始输入）"""
        ips = []
        
        # 从文本框获取
        text = self.text_input.get("1.0", tk.END).strip()
        if text:
            for line in text.splitlines():
                line = line.strip()
                if line:  # 非空行
                    ips.append(line)
        
        # 从文件获取
        if hasattr(self, 'current_file') and self.current_file:
            try:
                file_ips = read_ip_addresses_fast(self.current_file)
                ips.extend(file_ips)
            except Exception as e:
                messagebox.showerror("错误", f"读取文件失败: {e}")
        
        # 去重但保持顺序
        seen = set()
        unique_ips = []
        for ip in ips:
            if ip not in seen:
                seen.add(ip)
                unique_ips.append(ip)
        
        return unique_ips
    
    def start_query(self):
        """开始查询"""
        # 检查服务器连接状态
        if not self.server_connected:
            messagebox.showwarning("连接失败", 
                "无法连接到服务器，请先检测连接状态\n\n"
                "请确保:\n"
                "1. 服务器已启动\n"
                "2. 客户端和服务器在同一网络\n"
                "3. 联系开发人员获取帮助")
            return
        
        ips = self.get_ips()
        if not ips:
            messagebox.showwarning("提示", "请输入或选择IP地址")
            return
        
        self.total_ips = len(ips)
        self.results = []
        
        # 清空表格
        for item in self.tree.get_children():
            self.tree.delete(item)
        
        # 更新UI状态
        self.query_btn.config(state="disabled", text="查询中...")
        self.progress_var.set(0)
        self.progress_text.config(text=f"准备查询 {self.total_ips:,} 个IP地址...")
        self.bottom_label.config(text="正在查询中...")
        
        # 启动查询线程
        self.query_manager = BatchQueryManager(SERVER_URL, MAX_WORKERS, BATCH_SIZE)
        self.query_thread = threading.Thread(target=self._query_thread, args=(ips,))
        self.query_thread.daemon = True
        self.query_thread.start()
        
        # 启动进度更新线程
        self._start_progress_update()
    
    def _query_thread(self, ips):
        """查询线程"""
        start_time = time.time()
        
        try:
            # 执行批量查询
            self.results = self.query_manager.query_batch(ips)
            
            # 统计结果
            success_count = sum(1 for r in self.results if r.get('is_valid') and r.get('success'))
            fail_count = sum(1 for r in self.results if r.get('is_valid') and not r.get('success'))
            invalid_count = sum(1 for r in self.results if not r.get('is_valid'))
            total_time = time.time() - start_time
            
            # 在UI线程中更新
            self.root.after(0, lambda: self._on_query_complete(
                success_count, fail_count, invalid_count, total_time
            ))
            
        except Exception as e:
            self.root.after(0, lambda: self._on_query_error(str(e)))
    
    def _start_progress_update(self):
        """启动进度更新"""
        def update():
            while hasattr(self, 'query_manager') and self.query_manager:
                try:
                    # 从队列获取进度信息（非阻塞）
                    progress = self.query_manager.progress_queue.get(timeout=0.5)
                    
                    processed = progress['processed']
                    total = progress['total']
                    
                    # 更新进度条
                    percentage = (processed / total) * 100
                    self.progress_var.set(percentage)
                    
                    # 更新文本
                    if progress['batch'] > 0:
                        text = f"批次 {progress['batch']}/{progress['total_batches']} | "
                        text += f"完成 {processed:,}/{total:,} ({percentage:.1f}%)"
                    else:
                        text = f"单条查询 | 完成 {processed:,}/{total:,} ({percentage:.1f}%)"
                    
                    self.progress_text.config(text=text)
                    
                    # 计算速度
                    if processed > 100:
                        elapsed = time.time() - self.start_time
                        speed = processed / elapsed
                        self.speed_label.config(text=f"速度: {speed:.1f} 条/秒")
                    
                    # 更新表格（每100条更新一次）
                    if processed % 100 == 0:
                        self._update_table()
                        
                except queue.Empty:
                    # 检查查询是否完成
                    if not hasattr(self, 'query_thread') or not self.query_thread.is_alive():
                        break
                    continue
                except:
                    break
        
        self.start_time = time.time()
        threading.Thread(target=update, daemon=True).start()
    
    def _update_table(self):
        """更新表格显示"""
        # 清空表格
        for item in self.tree.get_children():
            self.tree.delete(item)
        
        # 显示最近100条结果
        display_results = self.results[-100:] if len(self.results) > 100 else self.results
        
        for result in display_results:
            ip = result.get('ip', result.get('original_ip', ''))
            
            # 获取位置信息
            country = result.get('country', '')
            region = result.get('region', '')
            city = result.get('city', '')
            location = result.get('location', '')
            isp = result.get('isp', '')
            
            # 格式化地理位置
            if location:
                location_display = location
            else:
                location_parts = []
                if country:
                    location_parts.append(country)
                if region:
                    location_parts.append(region)
                if city:
                    location_parts.append(city)
                location_display = ' '.join(location_parts) if location_parts else ''
            
            # 如果是无效IP地址，显示错误信息
            if not result.get('is_valid'):
                location_display = result.get('error', '无效IP地址')
            
            self.tree.insert("", "end", values=(
                ip, location_display, country, region, city, isp
            ))
    
    def _on_query_complete(self, success, fail, invalid, total_time):
        """查询完成回调"""
        self.query_btn.config(state="normal", text="🚀 开始查询")
        
        # 显示最终结果
        self._update_table()
        
        # 更新进度信息
        self.progress_var.set(100)
        self.progress_text.config(
            text=f"查询完成！成功: {success:,} 失败: {fail:,} 无效: {invalid:,} 耗时: {total_time:.1f}秒"
        )
        
        # 计算并显示平均速度
        if total_time > 0:
            speed = self.total_ips / total_time
            self.speed_label.config(text=f"平均速度: {speed:.1f} 条/秒")
        else:
            self.speed_label.config(text=f"平均速度: 0 条/秒")
        
        self.bottom_label.config(
            text=f"✓ 查询完成 | 总数: {self.total_ips:,} | "
                f"成功: {success:,} | 失败: {fail:,} | "
                f"无效: {invalid:,} | 耗时: {total_time:.1f}秒"
        )
        
        # 计算平均速度用于对话框显示
        if total_time > 0:
            avg_speed = self.total_ips / total_time
            avg_speed_text = f"{avg_speed:.1f}"
        else:
            avg_speed_text = "0"
        
        # 显示完成对话框
        messagebox.showinfo(
            "查询完成",
            f"查询完成！\n\n"
            f"• 总数量: {self.total_ips:,}\n"
            f"• 成功: {success:,}\n"
            f"• 失败: {fail:,}\n"
            f"• 无效: {invalid:,}\n"
            f"• 总耗时: {total_time:.1f}秒\n"
            f"• 平均速度: {avg_speed_text} 条/秒"
        )
    
    def _on_query_error(self, error_msg):
        """查询错误回调"""
        self.query_btn.config(state="normal", text="🚀 开始查询")
        messagebox.showerror("查询错误", "查询过程中发生错误，请联系开发人员")
    
    def export_results(self):
        """导出结果"""
        if not self.results:
            messagebox.showwarning("提示", "没有数据可导出")
            return
        
        file_path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[
                ("CSV文件", "*.csv"),
                ("Excel文件", "*.xlsx"),
                ("JSON文件", "*.json")
            ],
            initialfile=f"IP查询_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        
        if not file_path:
            return
        
        try:
            # 转换为DataFrame
            df_data = []
            for result in self.results:
                row = {
                    '原始输入': result.get('original_ip', ''),
                    '清洗后IP': result.get('cleaned_ip', ''),
                    '显示IP': result.get('ip', ''),
                    '起始IP': result.get('start_ip', ''),
                    '结束IP': result.get('end_ip', ''),
                    '是否有效': result.get('is_valid', False),
                    '查询成功': result.get('success', False),
                    '国家': result.get('country', ''),
                    '地区': result.get('region', ''),
                    '城市': result.get('city', ''),
                    '地理位置': result.get('location', ''),
                    'ISP': result.get('isp', ''),
                    '数据来源': result.get('source', ''),
                    '错误信息': result.get('error', ''),
                    '处理时间(ms)': result.get('processing_time', 0) * 1000
                }
                df_data.append(row)
            
            df = pd.DataFrame(df_data)
            
            # 根据文件类型保存
            if file_path.endswith('.xlsx'):
                df.to_excel(file_path, index=False)
            elif file_path.endswith('.json'):
                df.to_json(file_path, orient='records', force_ascii=False, indent=2)
            else:
                df.to_csv(file_path, index=False, encoding='utf-8-sig')
            
            messagebox.showinfo("成功", f"导出完成！\n文件: {file_path}")
            
        except Exception as e:
            messagebox.showerror("导出失败", f"导出文件时出错:\n{str(e)}")
    
    def clear_all(self):
        """清空所有"""
        # 停止查询
        if self.query_manager:
            self.query_manager.stop()
        
        # 清空UI
        self.text_input.delete("1.0", tk.END)
        if hasattr(self, 'current_file'):
            delattr(self, 'current_file')
        self.file_label.config(text="未选择文件")
        
        for item in self.tree.get_children():
            self.tree.delete(item)
        
        self.progress_var.set(0)
        self.progress_text.config(text="准备就绪")
        self.speed_label.config(text="")
        self.bottom_label.config(text="已清空")
        self.results = []

# ==================== 启动客户端 ====================
if __name__ == "__main__":
    print("=" * 60)
    print("IP地址查询客户端启动中...")
    print(f"服务器地址: {SERVER_URL}")
    print("功能特点:")
    print("  • 支持显示无效IP地址")
    print("  • 纯真IP库本地查询")
    print("  • ip.cn API备用查询")
    print("  • 高性能批量查询")
    print("  • 局域网访问限制")
    print("  • 启动时不强制检查服务器")
    print("=" * 60)
    
    root = tk.Tk()
    
    try:
        # 设置窗口图标（可选）
        try:
            root.iconbitmap('ip.ico')
        except:
            pass
        
        # 创建应用实例
        app = IPQueryApp(root)
        
        # 启动主循环
        root.mainloop()
        
    except Exception as e:
        messagebox.showerror("启动错误", f"客户端启动失败: {str(e)}")
        sys.exit(1)