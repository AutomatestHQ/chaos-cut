#!/usr/bin/env bash
# rog-thermal-cap.sh: owner-installed boot/session thermal cap helper for ASUS ROG GA401QM.
# Template reference in skills/workstation-fan-control/scripts/rog-thermal-cap.sh.
# Agents NEVER run sudo or overwrite /usr/local/sbin/*; owners inspect and run with --dry-run first.
#
# Reads optional KEY=VALUE config from /etc/default/rog-thermal-cap (override via ROG_THERMAL_CAP_CONFIG):
#   PPT_PL1=35                  (15..80 W)
#   PPT_PL2=45                  (15..80 W, >= PPT_PL1)
#   DISABLE_BOOST=1             (1 => cpufreq/boost=0, 0 => cpufreq/boost=1)
#   PLATFORM_PROFILE=performance (performance | balanced | quiet | preserve)
#
# Default PLATFORM_PROFILE=performance (NOT quiet) so GA401QM EC does not gate gpu_fan (fan2) to 0 RPM
# during active jobs while DISABLE_BOOST=1 + PPT PL1/PL2 caps keep CPU thermals bounded.
set -euo pipefail

DRY_RUN=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      echo "usage: $0 [--dry-run]"
      exit 0
      ;;
    *)
      echo "rog-thermal-cap: unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

CONFIG_FILE="${ROG_THERMAL_CAP_CONFIG:-/etc/default/rog-thermal-cap}"
SYSFS_ROOT="${ROG_THERMAL_CAP_SYSFS_ROOT:-/sys}"

PPT_PL1=35
PPT_PL2=45
DISABLE_BOOST=1
PLATFORM_PROFILE=performance

load_config() {
  local cfg="$1" raw line key val
  if [ -L "$cfg" ]; then
    echo "rog-thermal-cap: refusing symlink config: $cfg" >&2
    return 2
  fi
  [ -e "$cfg" ] || return 0
  if [ ! -f "$cfg" ] || [ ! -r "$cfg" ]; then
    echo "rog-thermal-cap: refusing non-regular or unreadable config: $cfg" >&2
    return 2
  fi
  while IFS= read -r raw || [ -n "$raw" ]; do
    line=$(printf '%s' "$raw" | tr -d '\r' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
    [ -z "$line" ] && continue
    case "$line" in \#*) continue ;; esac
    case "$line" in
      *=*)
        key="${line%%=*}"
        val="${line#*=}"
        key=$(printf '%s' "$key" | sed 's/[[:space:]]*$//')
        val=$(printf '%s' "$val" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
        # Strip matching single or double quotes
        case "$val" in
          \"*\") val="${val#\"}"; val="${val%\"}" ;;
          \'*\') val="${val#\'}"; val="${val%\'}" ;;
        esac
        case "$key" in
          PPT_PL1) PPT_PL1="$val" ;;
          PPT_PL2) PPT_PL2="$val" ;;
          DISABLE_BOOST) DISABLE_BOOST="$val" ;;
          PLATFORM_PROFILE) PLATFORM_PROFILE="$val" ;;
          *)
            echo "rog-thermal-cap: unknown config key '$key' in $cfg" >&2
            return 2
            ;;
        esac
        ;;
      *)
        echo "rog-thermal-cap: malformed config line in $cfg: $line" >&2
        return 2
        ;;
    esac
  done < "$cfg"
}

validate_int_range() {
  local name="$1" val="$2" lo="$3" hi="$4"
  case "$val" in
    ''|*[!0-9]*)
      echo "rog-thermal-cap: invalid integer $name='$val'" >&2
      return 2
      ;;
  esac
  # Strip leading zeros safely before base-10 arithmetic to avoid octal parsing or 64-bit overflow.
  val="${val#"${val%%[!0]*}"}"
  val="${val:-0}"
  if [ "${#val}" -gt 9 ]; then
    echo "rog-thermal-cap: $name=$val out of safe range [${lo}..${hi}]" >&2
    return 2
  fi
  val=$((10#$val))
  if [ "$val" -lt "$lo" ] || [ "$val" -gt "$hi" ]; then
    echo "rog-thermal-cap: $name=$val out of safe range [${lo}..${hi}]" >&2
    return 2
  fi
}

write_sysfs() {
  local path="$1" val="$2"
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] write ${val} -> ${path}"
    return 0
  fi
  if [ ! -e "$path" ]; then
    echo "rog-thermal-cap: warning: sysfs path missing, skipping: ${path}" >&2
    return 0
  fi
  if [ ! -w "$path" ]; then
    echo "rog-thermal-cap: cannot write ${path} (run with sudo, or pass --dry-run)" >&2
    return 2
  fi
  printf '%s\n' "$val" > "$path"
}

load_config "$CONFIG_FILE" || exit 2

validate_int_range "PPT_PL1" "$PPT_PL1" 15 80 || exit 2
validate_int_range "PPT_PL2" "$PPT_PL2" 15 80 || exit 2
PPT_PL1=$((10#$PPT_PL1))
PPT_PL2=$((10#$PPT_PL2))
if [ "$PPT_PL1" -gt "$PPT_PL2" ]; then
  echo "rog-thermal-cap: PPT_PL1 ($PPT_PL1) must be <= PPT_PL2 ($PPT_PL2)" >&2
  exit 2
fi

case "$DISABLE_BOOST" in
  0) BOOST_VAL=1 ;;
  1) BOOST_VAL=0 ;;
  *)
    echo "rog-thermal-cap: invalid DISABLE_BOOST='$DISABLE_BOOST' (expected 0 or 1)" >&2
    exit 2
    ;;
esac

case "$PLATFORM_PROFILE" in
  performance|balanced|quiet|preserve) ;;
  *)
    echo "rog-thermal-cap: invalid PLATFORM_PROFILE='$PLATFORM_PROFILE' (expected performance|balanced|quiet|preserve)" >&2
    exit 2
    ;;
esac

PROFILE_PATH="${SYSFS_ROOT}/firmware/acpi/platform_profile"
CHOICES_PATH="${SYSFS_ROOT}/firmware/acpi/platform_profile_choices"

if [ "$PLATFORM_PROFILE" != "preserve" ] && [ -r "$CHOICES_PATH" ]; then
  choices=$(tr '\n' ' ' < "$CHOICES_PATH" 2>/dev/null || true)
  case " ${choices} " in
    *" ${PLATFORM_PROFILE} "*) ;;
    *)
      echo "rog-thermal-cap: PLATFORM_PROFILE='${PLATFORM_PROFILE}' not in platform_profile_choices (${choices})" >&2
      exit 2
      ;;
  esac
fi

# Apply platform_profile FIRST so ASUS EC profile transitions do not reset PPT SPL/SPPT caps.
if [ "$PLATFORM_PROFILE" = "preserve" ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] preserve ${PROFILE_PATH} (no write)"
  fi
else
  if [ "$PLATFORM_PROFILE" = "quiet" ]; then
    echo "rog-thermal-cap: WARNING PLATFORM_PROFILE=quiet EC-gates gpu_fan (fan2) to 0 RPM on GA401QM during active jobs; prefer performance or preserve" >&2
  fi
  write_sysfs "$PROFILE_PATH" "$PLATFORM_PROFILE" || exit 2
fi

write_sysfs "${SYSFS_ROOT}/devices/system/cpu/cpufreq/boost" "$BOOST_VAL" || exit 2

for attr_val in "ppt_pl1_spl:${PPT_PL1}" "ppt_pl2_sppt:${PPT_PL2}"; do
  attr="${attr_val%%:*}"
  val="${attr_val##*:}"
  p="${SYSFS_ROOT}/class/firmware-attributes/asus-armoury/attributes/${attr}/current_value"
  write_sysfs "$p" "$val" || exit 2
done

cur_profile=$(cat "$PROFILE_PATH" 2>/dev/null || echo "?")
summary="ppt_pl1=${PPT_PL1}W ppt_pl2=${PPT_PL2}W boost=${BOOST_VAL} configured_profile=${PLATFORM_PROFILE} active_profile=${cur_profile}"
if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] summary: ${summary}"
else
  logger -t rog-thermal-cap "applied ${summary}" 2>/dev/null || true
fi
