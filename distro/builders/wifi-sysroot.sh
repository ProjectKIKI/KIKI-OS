# Sourced by the Wi-Fi recipes. Build against the target KI2 sysroot.
export PKG_CONFIG_PATH=
export CONFIG_SITE=/dev/null
export CFLAGS="--sysroot=$KI2_SYSROOT -B$KI2_SYSROOT/usr/lib64/ -isystem $KI2_SYSROOT/usr/include -O2 -march=x86-64-v2 -fstack-protector-strong"
export LDFLAGS="--sysroot=$KI2_SYSROOT $KI2_SYSROOT_LDFLAGS -Wl,-z,relro,-z,now"
