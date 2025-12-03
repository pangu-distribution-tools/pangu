#!/usr/bin/env python3
import os
import sys
import yaml
import subprocess
import argparse
import tempfile
import shutil
import platform
from pathlib import Path

class Pangu:
    def __init__(self, config_path):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        self.root = self.config['root']  # 环境根目录，如 `/var/lib/pangu/myenv`
        self.temp_dir = None

    def _create_temp_repo(self):
        """为dnf创建临时仓库配置文件"""
        self.temp_dir = tempfile.mkdtemp(prefix='pangu_repo_')
        repo_path = os.path.join(self.temp_dir, 'pangu.repo')
        
        repos = self.config.get('repos', {})
        if not repos:
            # 如果没有配置仓库，使用默认的Fedora仓库
            releasever = self.config.get('releasever', '39')
            arch = platform.machine()
            
            repos = {
                'fedora': {
                    'name': 'Fedora $releasever - $basearch',
                    'baseurl': f'https://download.fedoraproject.org/pub/fedora/linux/releases/{releasever}/Everything/{arch}/os/',
                    'enabled': 1,
                    'gpgcheck': 0  # 临时禁用gpg检查简化流程
                }
            }
        
        with open(repo_path, 'w') as f:
            for repo_name, repo_config in repos.items():
                f.write(f'[{repo_name}]\n')
                f.write(f'name={repo_config.get("name", repo_name)}\n')
                f.write(f'baseurl={repo_config.get("baseurl", "")}\n')
                f.write(f'enabled={repo_config.get("enabled", 1)}\n')
                f.write(f'gpgcheck={repo_config.get("gpgcheck", 0)}\n')
                f.write(f'gpgkey={repo_config.get("gpgkey", "")}\n')
                f.write('\n')
        
        return repo_path

    def _cleanup_temp_repo(self):
        """清理临时仓库文件"""
        if self.temp_dir and os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir)

    def create(self):
        """构建隔离环境"""
        print(f"Creating environment at {self.root}")
        
        # 确保目录存在
        os.makedirs(self.root, exist_ok=True)
        
        # 确保目录为空
        if os.listdir(self.root):
            print(f"Warning: Directory {self.root} is not empty!")
            response = input("Continue anyway? (y/N): ")
            if response.lower() != 'y':
                sys.exit(1)

        distro = self.config['distribution']
        if distro.startswith('fedora') or distro.startswith('centos') or distro.startswith('rhel'):
            self._create_with_dnf()
        elif distro.startswith('ubuntu') or distro.startswith('debian'):
            self._create_with_debootstrap()
        else:
            raise ValueError(f"Unsupported distribution: {distro}")

        # 在环境内创建永久的软件源配置文件
        self._setup_permanent_repos()
        print("Environment created successfully!")

    def _create_with_dnf(self):
        """使用dnf构建Fedora/RHEL系环境"""
        try:
            # 创建临时仓库配置文件
            repo_file = self._create_temp_repo()
            
            releasever = self.config.get('releasever', '39')
            arch = platform.machine()
            
            print(f"Creating Fedora/RHEL environment (releasever={releasever}, arch={arch})")
            
            # 方法1: 使用--config参数指定仓库配置文件
            # 这可以解决"未从installroot加载任何仓库"的问题
            cmd = [
                'sudo', 'dnf',
                f'--installroot={self.root}',
                '--config', repo_file,  # 使用我们创建的仓库文件
                f'--releasever={releasever}',
                '--setopt=install_weak_deps=False',
                '--nodocs',  # 不安装文档以减小体积
                '--assumeyes',  # 自动回答yes
                'install',
                'filesystem',  # 先安装基本的文件系统包
                'bash',        # 然后安装bash
                'coreutils',   # 核心工具
                'dnf',         # dnf自身
                'yum',         # yum兼容层
            ]
            
            print(f"Running: {' '.join(cmd)}")
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode != 0:
                print("First attempt failed, trying alternative method...")
                
                # 方法2: 如果方法1失败，尝试使用host的配置并设置仓库
                # 先确保基本的目录结构存在
                os.makedirs(os.path.join(self.root, 'etc', 'yum.repos.d'), exist_ok=True)
                os.makedirs(os.path.join(self.root, 'etc', 'pki', 'rpm-gpg'), exist_ok=True)
                
                # 复制仓库文件到目标环境
                shutil.copy(repo_file, os.path.join(self.root, 'etc', 'yum.repos.d', 'pangu.repo'))
                
                # 使用不同的命令组合
                cmd = [
                    'sudo', 'dnf',
                    f'--installroot={self.root}',
                    '--assumeyes',
                    '--nogpgcheck',  # 禁用gpg检查
                    'makecache'      # 先创建缓存
                ]
                
                print(f"Running makecache: {' '.join(cmd)}")
                subprocess.run(cmd, check=True)
                
                # 然后安装最小包组
                cmd = [
                    'sudo', 'dnf',
                    f'--installroot={self.root}',
                    '--assumeyes',
                    '--nogpgcheck',
                    'group', 'install', 'minimal'  # 使用group install安装最小环境
                ]
                
                print(f"Installing minimal group: {' '.join(cmd)}")
                result = subprocess.run(cmd, capture_output=True, text=True)
                
                if result.returncode != 0:
                    # 方法3: 如果group install失败，安装最基本的包
                    print("Group install failed, installing minimal packages...")
                    cmd = [
                        'sudo', 'dnf',
                        f'--installroot={self.root}',
                        '--assumeyes',
                        '--nogpgcheck',
                        'install',
                        '@core',  # 再次尝试core组
                        'dnf',
                        'yum'
                    ]
                    print(f"Installing core packages: {' '.join(cmd)}")
                    result = subprocess.run(cmd, capture_output=True, text=True)
            
            # 打印输出以便调试
            if result.stdout:
                print("STDOUT:", result.stdout[:500])  # 只显示前500字符
            if result.stderr:
                print("STDERR:", result.stderr[:500])
            
            if result.returncode != 0:
                raise subprocess.CalledProcessError(result.returncode, cmd, output=result.stdout, stderr=result.stderr)
                
        finally:
            # 清理临时文件
            self._cleanup_temp_repo()

    def _create_with_debootstrap(self):
        """使用debootstrap构建Debian/Ubuntu环境"""
        suite = self.config.get('suite', 'jammy')  # e.g., Ubuntu 22.04
        mirror = self.config.get('mirror', 'http://archive.ubuntu.com/ubuntu/')
        
        print(f"Creating Debian/Ubuntu environment (suite={suite})")
        
        cmd = ['sudo', 'debootstrap', suite, self.root, mirror]
        subprocess.run(cmd, check=True)

    def _setup_permanent_repos(self):
        """在环境根目录中设置永久的软件源配置"""
        distro = self.config['distribution']
        
        if distro.startswith('fedora') or distro.startswith('centos') or distro.startswith('rhel'):
            # 为Fedora/RHEL系创建仓库文件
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
                
        elif distro.startswith('ubuntu') or distro.startswith('debian'):
            # 为Debian/Ubuntu系创建sources.list
            sources_file = os.path.join(self.root, 'etc', 'apt', 'sources.list')
            
            mirror = self.config.get('mirror', 'http://archive.ubuntu.com/ubuntu/')
            suite = self.config.get('suite', 'jammy')
            components = self.config.get('components', 'main restricted universe multiverse')
            
            with open(sources_file, 'w') as f:
                f.write(f'deb {mirror} {suite} {components}\n')
                f.write(f'deb-src {mirror} {suite} {components}\n')
            
            print(f"Created sources.list: {sources_file}")

    def shell(self):
        """使用bwrap进入环境的shell"""
        bwrap_cmd = [
            'bwrap',
            '--unshare-all',  # 隔离所有命名空间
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
            '/bin/bash', '--login'
        ]
        
        # 为了挂载 /proc 等，通常需要root权限
        if os.geteuid() != 0:
            bwrap_cmd.insert(0, 'sudo')
        
        os.execvp(bwrap_cmd[0], bwrap_cmd)

    def run(self, user_cmd):
        """使用bwrap在环境中运行指定命令"""
        if not user_cmd:
            print("Error: No command specified.")
            sys.exit(1)
            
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
        
        bwrap_cmd.extend(user_cmd)
        
        if os.geteuid() != 0:
            bwrap_cmd.insert(0, 'sudo')
        
        subprocess.run(bwrap_cmd, check=True)

def main():
    parser = argparse.ArgumentParser(
        description='Pangu: A minimal mock-like tool using bwrap.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s create fedora.yaml     # Create a Fedora environment
  %(prog)s shell fedora.yaml      # Enter the environment shell
  %(prog)s run fedora.yaml -- ls -la  # Run command in environment
        """
    )
    
    subparsers = parser.add_subparsers(dest='command', required=True)

    create_parser = subparsers.add_parser('create', help='Create a new environment')
    create_parser.add_argument('config', help='Path to configuration file')

    shell_parser = subparsers.add_parser('shell', help='Enter the environment shell')
    shell_parser.add_argument('config', help='Path to configuration file')

    run_parser = subparsers.add_parser('run', help='Run a command in the environment')
    run_parser.add_argument('config', help='Path to configuration file')
    run_parser.add_argument('cmd', nargs=argparse.REMAINDER, help='Command to run')

    args = parser.parse_args()

    try:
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
