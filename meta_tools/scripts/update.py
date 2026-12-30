#! /usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright (c) 2024 Realtek Semiconductor Corp.
# SPDX-License-Identifier: Apache-2.0

import argparse
import glob
import os
import re
import shutil
import subprocess
import sys

import base.rtk_utils as utils

NUWA_SDK_GIT_HOOKS_DIR = 'tools/meta_tools/git_hooks'

def _run_west(args, cwd=None, check=True, capture_output=False):
    """Run west for workspace update.

    Unlike build/config, `update` does not require the project venv: syncing
    the manifest repos only needs west + git.  So prefer the venv's west when
    it exists, but fall back to a system-wide `west` on PATH when there is no
    venv yet.  (build/config keep requiring the venv via utils.check_venv().)
    """
    if os.path.exists(utils.VENV_PYTHON_EXECUTABLE):
        return utils.run_west(args, cwd=cwd, check=check, capture_output=capture_output)
    west = shutil.which('west')
    if not west:
        print("Error: no .venv and no system 'west' found on PATH. Install west "
              "(e.g. pip install --user west), or run nuwa.py build/config once "
              "to bootstrap the venv.")
        sys.exit(2)
    # Plain environment (no PYTHONNOUSERSITE) so a user-site west imports fine.
    return subprocess.run([west] + list(args), cwd=cwd, check=check,
                          capture_output=capture_output, text=True)

def update_git_hooks():
    result = _run_west(['list', '--format', '{path}'], capture_output=True, check=False)
    if result.returncode != 0:
        print("Error: Fail to get west repo list, please check the west environment")
        sys.exit(2)

    for repo in result.stdout.strip().split('\n'):
        if not repo:
            continue
        target_dir = os.path.join(repo, '.git', 'hooks')
        if os.path.exists(target_dir):
            hooks = glob.glob(NUWA_SDK_GIT_HOOKS_DIR + "/*")
            for hook in hooks:
                if os.path.isdir(hook):
                    pass
                elif os.path.isfile(hook):
                    shutil.copy(hook, target_dir)
                    os.chmod(os.path.join(target_dir, os.path.basename(hook)), 0o755)
                else:
                    pass
        else:
            print("Error: Repo '" + repo + "' damaged, no .git directory found")
            sys.exit(2)

def link_claude_md():
    """Link the shared CLAUDE.md into the workspace root.

    The root is not a git repository, so the file lives in meta_tools and the
    root only holds a symlink. An existing root file or a symlink to elsewhere
    is never overwritten or removed, it is reported as an error. Nothing is
    done when the shared file is not shipped, as in the public release.

    Returns (error, commands) for the caller to print last, or None.
    """
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..', '..'))
    source = os.path.join('tools', 'meta_tools', 'claude', 'CLAUDE.md')
    link = os.path.join(root, 'CLAUDE.md')
    if not os.path.isfile(os.path.join(root, source)):
        return None

    if os.name == 'nt':
        commands = ['del CLAUDE.md', 'mklink CLAUDE.md ' + source.replace('/', '\\')]
    else:
        commands = ['rm CLAUDE.md', 'ln -s ' + source + ' CLAUDE.md']

    if os.path.islink(link) and os.path.realpath(link) == os.path.realpath(os.path.join(root, source)):
        return None
    if os.path.lexists(link):
        return ("CLAUDE.md is not the shared one (back up what you need first)", commands)
    try:
        os.symlink(source, link)
    except OSError as e:
        error = "Fail to link CLAUDE.md: " + str(e)
        if os.name == 'nt':
            error += " (symlinks need Developer Mode or an administrator shell)"
        return (error, commands[1:])
    print("Link CLAUDE.md -> " + source)
    return None

def move_manifest_dir(manifest_dir):
    """Rename manifest_dir to self.path of west.yml, or keep it with a warning."""
    try:
        with open(os.path.join(manifest_dir, 'west.yml'), encoding='utf-8') as f:
            self_path = re.search(r'^  self:\n    path: ([\w.-]+)$', f.read(), re.MULTILINE)
    except OSError:
        return
    if not self_path or self_path.group(1) == manifest_dir:
        return
    new_dir = self_path.group(1)
    try:
        # os.rename() would silently replace an empty directory.
        if os.path.lexists(new_dir):
            raise FileExistsError(new_dir + " already exists")
        _run_west(['config', 'manifest.path', new_dir])
        try:
            os.rename(manifest_dir, new_dir)
        except OSError:
            _run_west(['config', 'manifest.path', manifest_dir])
            raise
    except (OSError, subprocess.CalledProcessError) as e:
        print("Warning: Fail to rename " + manifest_dir + " to " + new_dir + ", keep using "
              + manifest_dir + ": " + str(e))
        return
    print("Rename the manifest directory: " + manifest_dir + " -> " + new_dir)

    # A repository and its worktrees record each other's absolute path.
    git_dir = os.path.join(new_dir, '.git')
    if os.path.isfile(git_dir) or os.path.isdir(os.path.join(git_dir, 'worktrees')):
        if subprocess.run(["git", "worktree", "repair"], cwd=new_dir).returncode != 0:
            print("Warning: Fail to repair the git worktrees of " + new_dir)

def main(argc, argv):
    parser = argparse.ArgumentParser(description=None)
    parser.add_argument('-p', '--pristine', action='store_true', help='pristine build')

    args = parser.parse_args()

    print("Update...")

    if args.pristine:
        print("Clean workspace...")
        try:
            _run_west(["forall", "-c", "git reset --hard && git clean -fd"])
        except subprocess.CalledProcessError as e:
            print("Error: Failed to clean workspace:", e)
            sys.exit(1)
        print("Clean workspace done")

    print("Update manifest...")
    try:
        manifest_dir = utils.get_manifest_dir()
        subprocess.run(["git", "pull"], cwd=manifest_dir, check=True, text=True)
    except (subprocess.CalledProcessError, FileNotFoundError, RuntimeError) as e:
        print("Error: Failed to update manifest:", e)
        sys.exit(1)
    move_manifest_dir(manifest_dir)
    print("Update manifest done")

    print("Update workspace...")
    try:
        _run_west(["update", "-k", "-r"])
    except subprocess.CalledProcessError as e:
        print("Error: Failed to update workspace:", e)
        sys.exit(1)
    print("Update workspace done")

    print("Update Git hooks...")
    update_git_hooks()
    print("Update Git hooks done")

    claude_md_error = link_claude_md()

    print("Update done")

    if claude_md_error:
        message, commands = claude_md_error
        print("\n" + "!" * 72)
        print("ERROR: " + message + ". Run:")
        for command in commands:
            print("    " + command)
        print("then run update again.")
        print("!" * 72)
        sys.exit(1)

if __name__ == '__main__':
    main(len(sys.argv), sys.argv[1:])
