#!/usr/bin/env python3
import os
import sys
import yaml
import subprocess
import argparse
import tempfile
import shutil
import platform
import importlib
import pkgutil
from abc import ABC, abstractmethod
from pathlib import Path

# ============================================================================
# 插件基类和插件管理器
# ============================================================================

class BackendPlugin(ABC):
    """包管理器后端插件基类"""
    
    @staticmethod
    @abstractmethod
    def get_name():
        """返回后端名称（如 'dnf', 'apt'）"""
        pass
    
    @staticmethod
    @abstractmethod
    def get_supported_distros():
        """返回支持的发行版列表"""
        pass
    
    @abstractmethod
    def __init__(self, config, root_dir):
        """
        初始化后端
        
        Args:
            config: 配置字典
            root_dir: 环境根目录
        """
        self.config = config
        self.root = root_dir
    
    @abstractmethod
    def create_environment(self):
        """创建环境"""
        pass
    
    @abstractmethod
    def setup_repositories(self):
        """设置软件源"""
        pass
    
    @abstractmethod
    def install_packages(self, packages):
        """安装软件包"""
        pass
    
    @abstractmethod
    def run_in_environment(self, command):
        """在环境中运行命令（可选）"""
        pass

class PluginManager:
    """插件管理器"""
    
    _plugins = {}
    
    @classmethod
    def register_plugin(cls, plugin_class):
        """注册插件"""
        plugin_name = plugin_class.get_name()
        cls._plugins[plugin_name] = plugin_class
        print(f"Registered plugin: {plugin_name}")
        return plugin_class
    
    @classmethod
    def get_plugin(cls, plugin_name, config, root_dir):
        """获取插件实例"""
        if plugin_name not in cls._plugins:
            raise ValueError(f"Unknown backend plugin: {plugin_name}. Available: {list(cls._plugins.keys())}")
        
        plugin_class = cls._plugins[plugin_name]
        return plugin_class(config, root_dir)
    
    @classmethod
    def get_backend_for_distro(cls, distro):
        """根据发行版名称获取合适的后端"""
        for plugin_name, plugin_class in cls._plugins.items():
            if any(distro.startswith(supported) for supported in plugin_class.get_supported_distros()):
                return plugin_name
        raise ValueError(f"No backend found for distribution: {distro}")
    
    @classmethod
    def list_plugins(cls):
        """列出所有可用插件"""
        return list(cls._plugins.keys())

# ============================================================================
# DNF 后端插件（用于 Fedora, RHEL, CentOS）
# ============================================================================

@PluginManager.register_plugin
class DnfBackend(BackendPlugin):
    
    @staticmethod
    def get_name():
        return "dnf"
    
    @staticmethod
    def get_supported_distros():
        return ["fedora", "centos", "rhel", "almalinux", "rocky"]
    
    def __init__(self, config, root_dir):
        super().__init__(config, root_dir)
        self.temp_dir = None
        self.releasever = self.config.get('releasever', '39')
        self.arch = platform.machine()
    
    def _create_temp_repo(self):
        """创建临时仓库配置文件"""
        self.temp_dir = tempfile.mkdtemp(prefix='pangu_repo_')
        repo_path = os.path.join(self.temp_dir, 'pangu.repo')
        
        repos = self.config.get('repos', {})
        if not repos:
            # 默认仓库配置
            repos = {
                'fedora': {
                    'name': 'Fedora $releasever - $basearch',
                    'baseurl': f'https://download.fedoraproject.org/pub/fedora/linux/releases/{self.releasever}/Everything/{self.arch}/os/',
                    'enabled': 1,
                    'gpgcheck': 0
                }
            }
        
        with open(repo_path, 'w') as f:
            for repo_name, repo_config in repos.items():
                f.write(f'[{repo_name}]\n')
                f.write(f'name={repo_config.get("name", repo_name)}\n')
                f.write(f'baseurl={repo_config.get("baseurl", "")}\n')
                f.write(f'enabled={repo_config.get("enabled", 1)}\n')
                f.write(f'gpgcheck={repo_config.get("gpgcheck", 0)}\n')
                f.write('\n')
        
        return repo_path
    
    def _cleanup_temp_repo(self):
        """清理临时文件"""
        if self.temp_dir and os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)
    
    def create_environment(self):
        """使用dnf创建Fedora/RHEL环境"""
        print(f"Creating environment using DNF backend (releasever={self.releasever})")
        
        try:
            # 创建临时仓库文件
            repo_file = self._create_temp_repo()
            
            # 尝试多种方法创建环境
            methods = [
                self._method_install_basic_packages,
                self._method_group_install,
                self._method_core_group
            ]
            
            success = False
            last_error = None
            
            for method in methods:
                try:
                    method(repo_file)
                    success = True
                    break
                except subprocess.CalledProcessError as e:
                    last_error = e
                    print(f"Method {method.__name__} failed, trying next...")
            
            if not success:
                raise last_error
                
        finally:
            self._cleanup_temp_repo()
    
    def _method_install_basic_packages(self, repo_file):
        """方法1: 安装基本包"""
        cmd = [
            'sudo', 'dnf',
            f'--installroot={self.root}',
            '--config', repo_file,
            f'--releasever={self.releasever}',
            '--setopt=install_weak_deps=False',
            '--nodocs',
            '--assumeyes',
            'install',
            'filesystem', 'bash', 'coreutils', 'dnf', 'yum'
        ]
        
        print(f"Installing basic packages...")
        subprocess.run(cmd, check=True, capture_output=True)
    
    def _method_group_install(self, repo_file):
        """方法2: 安装最小包组"""
        # 先确保目录结构存在
        os.makedirs(os.path.join(self.root, 'etc', 'yum.repos.d'), exist_ok=True)
        shutil.copy(repo_file, os.path.join(self.root, 'etc', 'yum.repos.d', 'pangu.repo'))
        
        # 创建缓存
        cmd = [
            'sudo', 'dnf',
            f'--installroot={self.root}',
            '--assumeyes',
            '--nogpgcheck',
            'makecache'
        ]
        subprocess.run(cmd, check=True, capture_output=True)
        
        # 安装最小包组
        cmd = [
            'sudo', 'dnf',
            f'--installroot={self.root}',
            '--assumeyes',
            '--nogpgcheck',
            'group', 'install', 'minimal'
        ]
        print(f"Installing minimal group...")
        subprocess.run(cmd, check=True, capture_output=True)
    
    def _method_core_group(self, repo_file):
        """方法3: 尝试安装core包组"""
        cmd = [
            'sudo', 'dnf',
            f'--installroot={self.root}',
            '--config', repo_file,
            '--assumeyes',
            '--nogpgcheck',
            'install', '@core'
        ]
        print(f"Installing @core group...")
        subprocess.run(cmd, check=True, capture_output=True)
    
    def setup_repositories(self):
        """设置永久软件源"""
        repos_dir = os.path.join(self.root, 'etc', 'yum.repos.d')
        os.makedirs(repos_dir, exist_ok=True)
        
        repo_file = os.path.join(repos_dir, 'pangu.repo')
        repos = self.config.get('repos', {})
        
        if repos:
            with open(repo_file, 'w') as f:
                for repo_name, repo_config in repos.items():
                    f.write(f'[{repo_name}]\n')
                    f.write(f'name={repo_config.get("name", repo_name)}\n')
                    f.write(f'baseurl={repo_config.get("baseurl", "")}\n')
                    f.write(f'enabled={repo_config.get("enabled", 1)}\n')
                    f.write(f'gpgcheck={repo_config.get("gpgcheck", 1)}\n')
                    gpgkey = repo_config.get('gpgkey', '')
                    if gpgkey:
                        f.write(f'gpgkey={gpgkey}\n')
                    f.write('\n')
            print(f"Created repository file: {repo_file}")
    
    def install_packages(self, packages):
        """安装指定软件包"""
        if not packages:
            return
        
        cmd = [
            'sudo', 'dnf',
            f'--installroot={self.root}',
            '--assumeyes',
            '--nogpgcheck',
            'install'
        ]
        cmd.extend(packages)
        
        print(f"Installing packages: {packages}")
        subprocess.run(cmd, check=True, capture_output=True)
    
    def run_in_environment(self, command):
        """在环境中运行命令"""
        # DNF环境通常使用chroot或bwrap运行
        cmd = ['sudo', 'chroot', self.root] + command
        subprocess.run(cmd, check=True, capture_output=True)

# ============================================================================
# APT 后端插件（用于 Debian, Ubuntu）
# ============================================================================

@PluginManager.register_plugin
class AptBackend(BackendPlugin):
    
    @staticmethod
    def get_name():
        return "apt"
    
    @staticmethod
    def get_supported_distros():
        return ["ubuntu", "debian", "kali", "mint"]
    
    def __init__(self, config, root_dir):
        super().__init__(config, root_dir)
        self.suite = self.config.get('suite', 'jammy')
        self.mirror = self.config.get('mirror', 'http://archive.ubuntu.com/ubuntu/')
        self.components = self.config.get('components', 'main restricted universe multiverse')
    
    def create_environment(self):
        """使用debootstrap创建Debian/Ubuntu环境"""
        print(f"Creating environment using APT backend (suite={self.suite})")
        
        cmd = [
            'sudo', 'debootstrap',
            '--variant=minbase',
            '--include=apt,apt-utils,bash,coreutils',
            self.suite,
            self.root,
            self.mirror
        ]
        
        subprocess.run(cmd, check=True, capture_output=True)
    
    def setup_repositories(self):
        """设置APT软件源"""
        sources_file = os.path.join(self.root, 'etc', 'apt', 'sources.list')
        sources_dir = os.path.join(self.root, 'etc', 'apt', 'sources.list.d')
        
        os.makedirs(sources_dir, exist_ok=True)
        
        # 创建主sources.list
        with open(sources_file, 'w') as f:
            f.write(f'deb {self.mirror} {self.suite} {self.components}\n')
            f.write(f'deb-src {self.mirror} {self.suite} {self.components}\n')
        
        # 添加额外的仓库配置
        extra_repos = self.config.get('repos', [])
        for i, repo in enumerate(extra_repos):
            repo_file = os.path.join(sources_dir, f'pangu-{i+1}.list')
            with open(repo_file, 'w') as f:
                f.write(repo + '\n')
        
        print(f"Created sources.list: {sources_file}")
    
    def install_packages(self, packages):
        """安装指定软件包"""
        if not packages:
            return
        
        # 更新包列表
        cmd = ['sudo', 'chroot', self.root, 'apt-get', 'update']
        subprocess.run(cmd, check=True, capture_output=True)
        
        # 安装包
        cmd = ['sudo', 'chroot', self.root, 'apt-get', 'install', '-y']
        cmd.extend(packages)
        
        print(f"Installing packages: {packages}")
        subprocess.run(cmd, check=True, capture_output=True)
    
    def run_in_environment(self, command):
        """在环境中运行命令"""
        cmd = ['sudo', 'chroot', self.root] + command
        subprocess.run(cmd, check=True, capture_output=True)

# ============================================================================
# Pacman 后端插件示例（用于 Arch Linux）
# ============================================================================

@PluginManager.register_plugin
class PacmanBackend(BackendPlugin):
    
    @staticmethod
    def get_name():
        return "pacman"
    
    @staticmethod
    def get_supported_distros():
        return ["arch", "manjaro", "endeavouros"]
    
    def __init__(self, config, root_dir):
        super().__init__(config, root_dir)
        self.arch = platform.machine()
    
    def create_environment(self):
        """使用pacman创建Arch Linux环境（示例）"""
        print(f"Creating environment using Pacman backend (arch={self.arch})")
        
        # 注意：这里需要先创建基本的目录结构
        os.makedirs(self.root, exist_ok=True)
        
        # 对于Arch，通常使用pacstrap工具
        # 这里只是一个示例，实际使用需要安装pacstrap
        cmd = [
            'sudo', 'pacstrap', '-c', self.root,
            'base', 'base-devel', 'linux', 'linux-firmware'
        ]
        
        try:
            subprocess.run(cmd, check=True, capture_output=True)
        except FileNotFoundError:
            print("Warning: pacstrap not found. This is just an example implementation.")
            print("For Arch Linux, you need to install arch-install-scripts package.")
    
    def setup_repositories(self):
        """设置Pacman软件源"""
        pacman_conf = os.path.join(self.root, 'etc', 'pacman.conf')
        os.makedirs(os.path.dirname(pacman_conf), exist_ok=True)
        
        # 创建基本的pacman配置
        with open(pacman_conf, 'w') as f:
            f.write("""[options]
Architecture = auto
CheckSpace
SigLevel = Never
LocalFileSigLevel = Optional

[core]
Server = https://mirrors.aliyun.com/archlinux/$repo/os/$arch

[extra]
Server = https://mirrors.aliyun.com/archlinux/$repo/os/$arch

[community]
Server = https://mirrors.aliyun.com/archlinux/$repo/os/$arch
""")
        
        print(f"Created pacman.conf: {pacman_conf}")
    
    def install_packages(self, packages):
        """安装指定软件包"""
        if not packages:
            return
        
        cmd = ['sudo', 'arch-chroot', self.root, 'pacman', '-S', '--noconfirm']
        cmd.extend(packages)
        
        print(f"Installing packages: {packages}")
        subprocess.run(cmd, check=True, capture_output=True)
    
    def run_in_environment(self, command):
        """在环境中运行命令"""
        cmd = ['sudo', 'arch-chroot', self.root] + command
        subprocess.run(cmd, check=True, capture_output=True)

# ============================================================================
# 主程序 - Pangu
# ============================================================================

class Pangu:
    def __init__(self, config_path):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        
        self.root = self.config['root']
        self.backend_name = self.config.get('backend')
        self.distro = self.config['distribution']
        
        # 确定后端
        if not self.backend_name:
            self.backend_name = PluginManager.get_backend_for_distro(self.distro)
        
        # 创建后端实例
        self.backend = PluginManager.get_plugin(self.backend_name, self.config, self.root)
    
    def create(self):
        """构建隔离环境"""
        print(f"Creating environment at {self.root}")
        print(f"Using backend: {self.backend_name}")
        
        # 确保目录存在
        os.makedirs(self.root, exist_ok=True)
        
        # 检查目录是否为空
        if os.listdir(self.root):
            print(f"Warning: Directory {self.root} is not empty!")
            response = input("Continue anyway? (y/N): ")
            if response.lower() != 'y':
                sys.exit(1)
        
        # 使用后端创建环境
        self.backend.create_environment()
        
        # 设置软件源
        self.backend.setup_repositories()
        
        # 安装额外的包
        packages = self.config.get('packages', [])
        if packages:
            self.backend.install_packages(packages)
        
        print(f"Environment created successfully using {self.backend_name} backend!")
    
    def shell(self):
        """使用bwrap进入环境的shell"""
        bwrap_cmd = self._build_bwrap_command(['/bin/bash', '--login'])
        
        if os.geteuid() != 0:
            bwrap_cmd.insert(0, 'sudo')
        
        os.execvp(bwrap_cmd[0], bwrap_cmd)
    
    def run(self, user_cmd):
        """使用bwrap在环境中运行指定命令"""
        if not user_cmd:
            print("Error: No command specified.")
            sys.exit(1)
        
        bwrap_cmd = self._build_bwrap_command(user_cmd)
        
        if os.geteuid() != 0:
            bwrap_cmd.insert(0, 'sudo')
        
        subprocess.run(bwrap_cmd, check=True)
    
    def _build_bwrap_command(self, command):
        """构建bwrap命令"""
        bwrap_cmd = [
            'bwrap',
            '--unshare-all',
            '--hostname', 'pangu',
            '--die-with-parent',
            '--bind', self.root, '/',
            '--proc', '/proc',
            '--dev', '/dev',
            '--dev-bind', '/dev/pts', '/dev/pts',
            '--tmpfs', '/tmp',
            '--tmpfs', '/run',
            '--ro-bind', '/etc/resolv.conf', '/etc/resolv.conf',
            '--ro-bind', '/etc/hosts', '/etc/hosts',
            '--chdir', '/',
        ]
        
        # 根据后端类型添加特定挂载
        if self.backend_name == 'dnf':
            # Fedora/RHEL 系可能需要额外的挂载
            pass
        elif self.backend_name == 'apt':
            # Debian/Ubuntu 系
            pass
        elif self.backend_name == 'pacman':
            # Arch 系
            pass
        
        bwrap_cmd.extend(command)
        return bwrap_cmd

# ============================================================================
# 动态加载插件的扩展功能
# ============================================================================

def load_external_plugins(plugin_dir=None):
    """
    动态加载外部插件
    
    Args:
        plugin_dir: 插件目录路径
    """
    if plugin_dir is None:
        # 默认插件目录
        plugin_dir = os.path.join(os.path.dirname(__file__), 'plugins')
    
    if not os.path.exists(plugin_dir):
        return
    
    # 将插件目录添加到Python路径
    sys.path.insert(0, plugin_dir)
    
    # 加载所有.py文件作为插件
    for file in os.listdir(plugin_dir):
        if file.endswith('.py') and not file.startswith('_'):
            module_name = file[:-3]
            try:
                module = importlib.import_module(module_name)
                # 检查模块中是否有BackendPlugin的子类
                for attr_name in dir(module):
                    attr = getattr(module, attr_name)
                    if (isinstance(attr, type) and 
                        issubclass(attr, BackendPlugin) and 
                        attr is not BackendPlugin):
                        PluginManager.register_plugin(attr)
            except Exception as e:
                print(f"Failed to load plugin {module_name}: {e}")

# ============================================================================
# 命令行接口
# ============================================================================

def main():
    parser = argparse.ArgumentParser(
        description='Pangu: A minimal mock-like tool using bwrap.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s create fedora.yaml     # Create a Fedora environment
  %(prog)s shell fedora.yaml      # Enter the environment shell
  %(prog)s run fedora.yaml -- ls -la  # Run command in environment
  %(prog)s list-plugins           # List available backend plugins
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', help='Command to execute')
    
    # create 命令
    create_parser = subparsers.add_parser('create', help='Create a new environment')
    create_parser.add_argument('config', help='Path to configuration file')
    
    # shell 命令
    shell_parser = subparsers.add_parser('shell', help='Enter the environment shell')
    shell_parser.add_argument('config', help='Path to configuration file')
    
    # run 命令
    run_parser = subparsers.add_parser('run', help='Run a command in the environment')
    run_parser.add_argument('config', help='Path to configuration file')
    run_parser.add_argument('cmd', nargs=argparse.REMAINDER, help='Command to run')
    
    # list-plugins 命令
    list_parser = subparsers.add_parser('list-plugins', help='List available backend plugins')
    
    args = parser.parse_args()
    
    # 处理 list-plugins 命令
    if args.command == 'list-plugins':
        print("Available backend plugins:")
        for plugin in PluginManager.list_plugins():
            plugin_class = PluginManager._plugins[plugin]
            distros = plugin_class.get_supported_distros()
            print(f"  - {plugin}: {', '.join(distros)}")
        return
    
    # 其他命令需要配置文件
    if not hasattr(args, 'config') and args.command not in ['list-plugins']:
        parser.error(f"Command '{args.command}' requires a config file")
    
    try:
        # 加载外部插件
        load_external_plugins()
        
        # 创建Pangu实例并执行命令
        pangu = Pangu(args.config)
        
        if args.command == 'create':
            pangu.create()
        elif args.command == 'shell':
            pangu.shell()
        elif args.command == 'run':
            pangu.run(args.cmd)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

if __name__ == '__main__':
    main()
