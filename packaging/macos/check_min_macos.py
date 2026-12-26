"""Stops the release when a file inside the finished app needs a newer macOS than the app promises (LSMinimumSystemVersion,
set in packaging/gac.spec). The build runs on a newer macOS, so a library that is too new starts there and only fails on
somebody's older Mac.   python packaging/macos/check_min_macos.py "dist/GAC Card Scanner.app" """

import os, plistlib, struct, sys

LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION = 0x24, 0x32


def parts(data):
    """{processor: lowest macOS as (major, minor)} for a macOS program or library file; {} for any other file."""
    if len(data) < 32:
        return {}
    magic, count = struct.unpack(">II", data[:8])
    if magic in (0xCAFEBABE, 0xCAFEBABF) and count < 20:  # one file for several processors (Java uses the same mark)
        out, entry = {}, struct.Struct(">IIIII" if magic == 0xCAFEBABE else ">IIQQII")
        for i in range(count):
            _cpu, _sub, offset, size = entry.unpack_from(data, 8 + i * entry.size)[:4]
            out |= parts(data[offset : offset + size])
        return out
    if data[:4] != b"\xcf\xfa\xed\xfe":
        return {}
    cpu, _sub, _type, commands = struct.unpack_from("<IIII", data, 4)
    version, at = 0, 32
    for _ in range(commands):
        cmd, size, a, b = struct.unpack_from("<IIII", data, at)
        if cmd in (LC_VERSION_MIN_MACOSX, LC_BUILD_VERSION):
            version = max(version, a if cmd == LC_VERSION_MIN_MACOSX else b)
        at += size
    return {cpu: (version >> 16, version >> 8 & 0xFF)}


def main(app):
    contents = os.path.join(app, "Contents")
    with open(os.path.join(contents, "Info.plist"), "rb") as f:
        info = plistlib.load(f)
    promised = tuple(int(n) for n in (info["LSMinimumSystemVersion"] + ".0").split(".")[:2])

    def read(path):
        with open(path, "rb") as f:
            return parts(f.read())

    cpus = read(
        os.path.join(contents, "MacOS", info["CFBundleExecutable"])
    )  # the other half of a shared file is not used
    needs = {}
    for folder, _dirs, names in os.walk(contents):
        for path in (os.path.join(folder, n) for n in names):
            if not os.path.islink(path):
                found = [v for cpu, v in read(path).items() if cpu in cpus]
                if found:
                    needs[os.path.relpath(path, contents)] = max(found)
    if not needs:
        sys.exit(f"No program files found in {app}")
    too_new = sorted(p for p, v in needs.items() if v > promised)
    for p in too_new:
        print(f"::error::{p} needs macOS {needs[p][0]}.{needs[p][1]}")
    if too_new:
        sys.exit(
            f"{len(too_new)} of {len(needs)} files need a newer macOS than the promised {promised[0]}.{promised[1]}"
        )
    top = max(needs.values())
    print(f"{len(needs)} files checked: they run on macOS {top[0]}.{top[1]}, promised is {promised[0]}.{promised[1]}")


if __name__ == "__main__":
    main(sys.argv[1])
