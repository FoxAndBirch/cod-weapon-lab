# OpenAssetTools (vendored)

`Unlinker.exe` and `Linker.exe` come from **OpenAssetTools** by Laupetin:
<https://github.com/Laupetin/OpenAssetTools>

They are used to read weapon assets out of the games' fastfiles (`.ff`) and, where
supported, to build them back in. They are separate programs invoked as
subprocesses; Weapon Lab does not link against them.

OpenAssetTools is licensed **GPL-3.0**; the full text is in `LICENSE` beside this
file. Source for these binaries is available at the URL above.

`raw/` holds the per-game template assets the Linker needs.

## Local Linker fix

`Linker.exe` is built as a 32-bit Release binary from upstream commit
`209d0105c3330e4d938965f336c7e4892b63a18e` plus
`patches/0001-Fix-case-insensitive-ignored-asset-lookup.patch`. The patch makes OAT's
ignored-asset lookup use the same normalized names as its asset pools. Without
that normalization, mixed-case IW5 weapon animation fields bypass reference
rows and are linked as duplicate concrete animations.

CodLab's ordinary `mod.ff` and full `patch_mp.ff` build paths both resolve this
vendored executable, so the fix applies to both delivery modes. An offline
51-weapon ordinary build completed with zero concrete xanims and 2,009 xanim
references; the previous installed mod carried 1,980 concrete xanims.

The patched Linker's SHA-256 is
`dfc51d40f5b9348d805b4ff8fb6fe4de29a9f088a82d920bd52f98b304362e2d`.
`Unlinker.exe` remains the upstream release binary.
