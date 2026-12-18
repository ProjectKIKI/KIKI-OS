for delay in 1 1 1 0; do
  for link in /sys/class/net/*; do
    case "$link" in */lo) continue ;; esac
    if read -r carrier 2>/dev/null < "$link/carrier" && [ "$carrier" = 1 ]; then exit 0; fi
  done
  if [ "$delay" = 1 ]; then sleep 1 || exit 255; fi
done
exit 1
