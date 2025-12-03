#!/usr/bin/env python3
import os
import sys
import yaml
import subprocess
import argparse

class Pangu:
    def __init__(self, config_path):
        with open(config_path, 'r') as f:
            self.config = yaml.safe_load(f)
        self.root = self.config['root']  # 环境根目录，如 `/var/lib/pangu/myenv`

    def create(self):
        """构建隔离环境"""
        print(f"Creating environment at {self.root}")
        os.makedirs(self.root, exist_ok=True)

        distro = self.config['distribution']
        if distro.startswith('fedora') or distro.startswith('centos'):
            self._create_with_dnf()
        elif distro.startswith('ubuntu') or distro.startswith('debian'):
            self._create_with_debootstrap()
        else:
            raise ValueError(f"Unsupported distribution: {distro}")

        # 在环境内创建基础的软件源配置文件
        self._setup_repos()
        print("Environment created.")

    def _create_with_dnf(self):
        """使用dnf构建环境[citation:3]"""
        releasever = self.config.get('releasever', '39')  # e.g., Fedora 39
        # 注意：这里需要先配置一个临时的 .repo 文件，或者使用 --config 选项
        cmd = [
            'sudo', 'dnf',
            f'--installroot={self.root}',
            f'--releasever={releasever}',
            '--setopt=install_weak_deps=False',
            'install', '-y',
            '@core'  # 安装最小核心组
        ]
        subprocess.run(cmd, check=True)

    def _create_with_debootstrap(self):
        """使用debootstrap构建环境[citation:4]"""
        suite = self.config.get('suite', 'jammy')  # e.g., Ubuntu 22.04
        mirror = self.config.get('mirror', 'http://archive.ubuntu.com/ubuntu/')
        cmd = ['sudo', 'debootstrap', suite, self.root, mirror]
        subprocess.run(cmd, check=True)

    def _setup_repos(self):
        """根据配置，在环境根目录下创建软件源文件"""
        # 此处简化为将配置中的源内容写入文件
        # 对于dnf：写入 /etc/yum.repos.d/pangu.repo
        # 对于apt：写入 /etc/apt/sources.list.d/pangu.list
        pass

    def shell(self):
        """使用bwrap进入环境的shell[citation:1]"""
        bwrap_cmd = [
            'bwrap',
            '--unshare-all',  # 隔离所有命名空间
            '--hostname', 'pangu',
            '--die-with-parent',
            '--bind', self.root, '/',
            '--proc', '/proc',
            '--dev', '/dev',
            '--ro-bind', '/etc/resolv.conf', '/etc/resolv.conf',  # 网络
            '/bin/bash'  # 在环境中启动bash
        ]
        # 为了挂载 /proc 等，通常需要root权限
        if os.geteuid() != 0:
            bwrap_cmd.insert(0, 'sudo')
        os.execvp(bwrap_cmd[0], bwrap_cmd)

    def run(self, user_cmd):
        """使用bwrap在环境中运行指定命令"""
        bwrap_cmd = [
            'bwrap',
            '--unshare-all',
            '--hostname', 'pangu',
            '--die-with-parent',
            '--bind', self.root, '/',
            '--proc', '/proc',
            '--dev', '/dev',
            '--ro-bind', '/etc/resolv.conf', '/etc/resolv.conf',
        ]
        bwrap_cmd.extend(user_cmd)  # 追加用户要执行的命令
        if os.geteuid() != 0:
            bwrap_cmd.insert(0, 'sudo')
        subprocess.run(bwrap_cmd, check=True)

def main():
    parser = argparse.ArgumentParser(description='Pangu: A minimal mock-like tool using bwrap.')
    subparsers = parser.add_subparsers(dest='command', required=True)

    create_parser = subparsers.add_parser('create', help='Create a new environment')
    create_parser.add_argument('config', help='Path to configuration file')

    shell_parser = subparsers.add_parser('shell', help='Enter the environment shell')
    shell_parser.add_argument('config', help='Path to configuration file')

    run_parser = subparsers.add_parser('run', help='Run a command in the environment')
    run_parser.add_argument('config', help='Path to configuration file')
    run_parser.add_argument('cmd', nargs=argparse.REMAINDER, help='Command to run')

    args = parser.parse_args()

    pangu = Pangu(args.config)

    if args.command == 'create':
        pangu.create()
    elif args.command == 'shell':
        pangu.shell()
    elif args.command == 'run':
        if not args.cmd:
            print("Error: No command specified to run.")
            sys.exit(1)
        pangu.run(args.cmd)

if __name__ == '__main__':
    main()

