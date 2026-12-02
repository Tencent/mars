#!/usr/bin/env python3
import os
import sys
import glob
import time
import shutil
import platform
import subprocess

from mars_utils import *


SCRIPT_PATH = os.path.split(os.path.realpath(__file__))[0]

def system_is_windows():
    return platform.system() == 'Windows'

if system_is_windows():
    ANDROID_GENERATOR = '-G "Unix Makefiles"'
else:
    ANDROID_GENERATOR = ''

try:
    NDK_ROOT = os.environ['NDK_ROOT']
except KeyError as identifier:
    NDK_ROOT = ''


BUILD_OUT_PATH = 'cmake_build/Android'
ANDROID_LIBS_INSTALL_PATH = BUILD_OUT_PATH + '/'
ANDROID_BUILD_CMD = 'cmake "%s" %s -DANDROID_ABI="%s" ' \
                    '-DCMAKE_BUILD_TYPE=Release -DCMAKE_TOOLCHAIN_FILE=%s/build/cmake/android.toolchain.cmake ' \
                    '-DANDROID_TOOLCHAIN=clang -DANDROID_NDK=%s ' \
                    '-DANDROID_PLATFORM=android-21 ' \
                    '-DANDROID_STL="c++_shared" ' \
                    '&& cmake --build . %s --config Release -- -j8'
ANDROID_SYMBOL_PATH = 'libraries/mars_android_sdk/obj/local/'
ANDROID_LIBS_PATH = 'libraries/mars_android_sdk/libs/'
ANDROID_XLOG_SYMBOL_PATH = 'libraries/mars_xlog_sdk/obj/local/'
ANDROID_XLOG_LIBS_PATH = 'libraries/mars_xlog_sdk/libs/'


ANDROID_ABI_TRIPLES = {
        'armeabi-v7a': 'arm-linux-androideabi',
        'arm64-v8a': 'aarch64-linux-android',
        'x86': 'i686-linux-android',
        'x86_64': 'x86_64-linux-android',
        }


def get_llvm_prebuilt_dir():
    prebuilt_root = os.path.join(NDK_ROOT, 'toolchains', 'llvm', 'prebuilt')
    candidates = glob.glob(os.path.join(prebuilt_root, '*'))
    if not candidates:
        raise RuntimeError('LLVM toolchain not found under %s. Android NDK r28 or newer is required.' % prebuilt_root)

    host_prefix = {
            'Darwin': 'darwin-',
            'Linux': 'linux-',
            'Windows': 'windows-',
            }.get(platform.system())
    for candidate in candidates:
        if host_prefix and os.path.basename(candidate).startswith(host_prefix):
            return candidate
    raise RuntimeError('No LLVM toolchain for host %s under %s' % (platform.system(), prebuilt_root))


def require_supported_ndk():
    properties_path = os.path.join(NDK_ROOT, 'source.properties')
    with open(properties_path, 'r') as properties_file:
        for line in properties_file:
            if line.startswith('Pkg.Revision'):
                revision = line.split('=', 1)[1].strip()
                if int(revision.split('.', 1)[0]) < 28:
                    raise RuntimeError(
                            'Android NDK r28 or newer is required for 16 KiB page-size support; found %s'
                            % revision)
                return
    raise RuntimeError('Unable to read the NDK revision from %s' % properties_path)


def get_android_strip_cmd(arch):
    if arch not in ANDROID_ABI_TRIPLES:
        raise RuntimeError('Unsupported Android ABI: %s' % arch)
    strip_cmd = os.path.join(get_llvm_prebuilt_dir(), 'bin', 'llvm-strip')
    print('Android strip cmd:%s' %(strip_cmd))
    return strip_cmd


def get_android_stl_file(arch):
    if arch not in ANDROID_ABI_TRIPLES:
        raise RuntimeError('Unsupported Android ABI: %s' % arch)
    return os.path.join(
            get_llvm_prebuilt_dir(),
            'sysroot',
            'usr',
            'lib',
            ANDROID_ABI_TRIPLES[arch],
            'libc++_shared.so')


def verify_elf_alignment(path, minimum_alignment):
    readelf = os.path.join(get_llvm_prebuilt_dir(), 'bin', 'llvm-readelf')
    result = subprocess.run(
            [readelf, '-lW', path],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True)
    load_alignments = []
    load_segments = []
    relro_segments = []
    for line in result.stdout.splitlines():
        columns = line.split()
        if not columns:
            continue
        if columns[0] == 'LOAD':
            load_alignments.append(int(columns[-1], 0))
            virtual_address = int(columns[2], 0)
            load_segments.append((virtual_address, virtual_address + int(columns[5], 0)))
        elif columns[0] == 'GNU_RELRO':
            virtual_address = int(columns[2], 0)
            relro_segments.append((virtual_address, virtual_address + int(columns[5], 0)))
    if not load_alignments:
        raise RuntimeError('No ELF LOAD segments found in %s' % path)
    if min(load_alignments) < minimum_alignment:
        raise RuntimeError(
                '%s has LOAD alignment %d, expected at least %d'
                % (path, min(load_alignments), minimum_alignment))

    for relro_start, relro_end in relro_segments:
        if relro_end % minimum_alignment == 0:
            continue
        containing_loads = [
                (load_start, load_end)
                for load_start, load_end in load_segments
                if load_start <= relro_start and relro_end <= load_end
                ]
        if not containing_loads or all(load_end != relro_end for _, load_end in containing_loads):
            raise RuntimeError(
                    '%s has an unaligned GNU_RELRO end address 0x%x followed by writable data'
                    % (path, relro_end))
    print('Verified %d-byte ELF alignment: %s' % (minimum_alignment, path))


def build_android(incremental, arch, target_option=''):

    before_time = time.time()
    
    clean(BUILD_OUT_PATH, incremental)
    os.chdir(BUILD_OUT_PATH)
    
    build_cmd = ANDROID_BUILD_CMD %(SCRIPT_PATH, ANDROID_GENERATOR, arch, NDK_ROOT, NDK_ROOT, target_option)
    print("build cmd:" + build_cmd)
    ret = os.system(build_cmd)
    os.chdir(SCRIPT_PATH)

    if 0 != ret:
        print('!!!!!!!!!!!!!!!!!!build fail!!!!!!!!!!!!!!!!!!!!')
        return False

    if len(target_option) > 0:
        symbol_path = ANDROID_XLOG_SYMBOL_PATH
        lib_path = ANDROID_XLOG_LIBS_PATH
    else:
        symbol_path = ANDROID_SYMBOL_PATH
        lib_path = ANDROID_LIBS_PATH

    if not os.path.exists(symbol_path):
        os.makedirs(symbol_path)

    symbol_path = symbol_path + arch
    if os.path.exists(symbol_path):
        shutil.rmtree(symbol_path)

    os.mkdir(symbol_path)

    
    if not os.path.exists(lib_path):
        os.makedirs(lib_path)

    lib_path = lib_path + arch
    if os.path.exists(lib_path):
        shutil.rmtree(lib_path)

    os.mkdir(lib_path)


    for f in glob.glob(ANDROID_LIBS_INSTALL_PATH + "*.so"):
        shutil.copy(f, symbol_path)
        shutil.copy(f, lib_path)

    # Copy the modern NDK's shared C++ runtime for this ABI.
    stl_file = get_android_stl_file(arch)
    shutil.copy(stl_file, symbol_path)
    shutil.copy(stl_file, lib_path)


    # Strip release binaries, then enforce 16 KiB alignment for the 64-bit
    # ABIs used by 16 KiB devices. Android's official check keeps 32-bit ABIs
    # at their existing 4 KiB requirement.
    strip_cmd = get_android_strip_cmd(arch)
    minimum_alignment = 16384 if arch in ('arm64-v8a', 'x86_64') else 4096
    for f in glob.glob('%s/*.so' %(lib_path)):
        subprocess.run([strip_cmd, f], check=True)
        verify_elf_alignment(f, minimum_alignment)

    print('==================Output========================')
    print('libs(release): %s' %(lib_path))
    print('symbols(must store permanently): %s' %(symbol_path))


    after_time = time.time()

    print("use time:%d s" % (int(after_time - before_time)))
    return True

def main(incremental, archs, target_option='', tag=''):
    if not check_ndk_env():
        return False
    require_supported_ndk()

    gen_mars_revision_file(SCRIPT_PATH + '/comm', tag)

    # if os.path.exists(ANDROID_LIBS_PATH):
    #     shutil.rmtree(ANDROID_LIBS_PATH)

    # if os.path.exists(ANDROID_SYMBOL_PATH):
    #     shutil.rmtree(ANDROID_SYMBOL_PATH)

    for arch in archs:
        if not build_android(incremental, arch, target_option):
            return False
    return True

if __name__ == '__main__':

    success = True
    while True:
        if len(sys.argv) >= 3:
            archs = sys.argv[2:]
            success = main(False, archs, tag=sys.argv[1])
            break
        else:
            archs = {'armeabi-v7a', 'arm64-v8a'}
            num = input('Enter menu:\n1. Clean && build mars.\n2. Build incrementally mars.\n3. Clean && build xlog.\n4. Exit\n')
            if num == '1':
                success = main(False, archs)
                break
            elif num == '2':
                success = main(True, archs)
                break
            elif num == '3':
                success = main(False, archs, '--target libzstd_static marsxlog')
                break
            elif num == '4':
                break
            else:
                success = main(False, archs)
                break
    sys.exit(0 if success else 1)


