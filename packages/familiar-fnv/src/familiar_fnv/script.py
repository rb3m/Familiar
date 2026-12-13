"""JIP LN NVSE Script Runner and CompileScript UDF generator/installer."""
# ruff: noqa: E501

import shutil
from datetime import UTC, datetime
from pathlib import Path

from familiar.interfaces import load_data

MAX_SCRIPT_BYTES = 16384

_LN_TEMPLATE = """\
; Familiar load-game hook (JIP Script Runner).
; Sets a temporary per-load session ID and registers the compiled tick UDF.
ref rTick
ref rMarkers
Player.AuxVarSetFlt "*FamiliarSession" (GetRandomInRange 100000 999999)
Player.AuxVarSetFlt "*FamiliarMarkerSession" 0
let rMarkers := CompileScript "familiar_markers.txt" 1
Player.AuxVarSetRef "*FamiliarMarkerUDF" rMarkers
let rTick := CompileScript "familiar_tick.txt" 1
if rTick
    SetGameMainLoopCallback rTick 1 {loop_frame_delay} 11
endif
"""

_GR_TEMPLATE = """\
; Familiar game-restart hook (JIP Script Runner).
; Registers the compiled OnAdd pickup logger once per game launch.
ref rOnAdd
let rOnAdd := CompileScript "familiar_onadd.txt" 1
if rOnAdd
    SetEventHandler "OnAdd" rOnAdd
endif
"""

_DISCONNECT_TEMPLATE = """\
; Familiar disconnect marker for Fallout: New Vegas.
WriteStringToFile "{telemetry_filename}" 0 "STATE|disconnected%rEND%r"
"""

_TICK_UDF_TEMPLATE = """\
; Familiar telemetry tick UDF (compiled via CompileScript from Data/NVSE/user_defined_functions/).
begin function {{}}
    ref rCell
    ref rWorld
    ref rQuest
    ref rWeapon
    ref rRadio
    ref rCrosshair
    ref rMate
    ref rRep
    ref rCaps
    ref rMarkers
    ref rMarkerWorld
    array_var aMates
    array_var aReps
    array_var aEntry
    float fSession
    float fHP
    float fMaxHP
    float fRads
    float fCarry
    float fMaxCarry
    float fKarma
    float fHour
    float fX
    float fY
    float fZ
    float fMarkerSession
    float fFamePct
    float fInfamyPct
    float fV1
    float fV2
    float fV3
    float fV4
    float fV5
    float fV6
    float fV7
    int iLevel
    int iCaps
    int iInCombat
    int iSneaking
    int iMenu
    int iInterior
    int iQuestsDone
    int iKills
    int iHardcore
    int iLocsDiscovered
    int iMarkerLocs
    string_var sOut
    string_var sLine

    let fSession := Player.AuxVarGetFlt "*FamiliarSession"
    let rCaps := BuildRef 0 15
    let fHP := Player.GetAV Health
    let fMaxHP := Player.GetBaseAV Health
    let fRads := Player.GetAV RadiationRads
    let fCarry := Player.GetAV InventoryWeight
    let fMaxCarry := Player.GetAV CarryWeight
    let fKarma := Player.GetAV Karma
    let iLevel := Player.GetLevel
    let iCaps := Player.GetItemCount rCaps
    let iInCombat := Player.IsInCombat
    let iSneaking := Player.IsSneaking
    let iMenu := GetActiveMenuMode
    let iInterior := Player.IsInInterior
    let fHour := GameHour
    let iQuestsDone := GetPCMiscStat "Quests Completed"
    let iKills := GetPCMiscStat "Total Things Killed"
    let iHardcore := Player.IsHardcore
    let iLocsDiscovered := GetPCMiscStat "Locations Discovered"
    let fX := Player.GetPos X
    let fY := Player.GetPos Y
    let fZ := Player.GetPos Z

    let rCell := Player.GetParentCell
    let rWorld := Player.GetParentWorldspace
    let rQuest := GetActiveQuest
    let rWeapon := Player.GetEquippedObject 5
    let rRadio := GetPipboyRadio
    let rCrosshair := GetCrosshairRef

    let rMarkers := Player.AuxVarGetRef "*FamiliarMarkerUDF"
    let rMarkerWorld := Player.AuxVarGetRef "*FamiliarMarkerWorld"
    let fMarkerSession := Player.AuxVarGetFlt "*FamiliarMarkerSession"
    let iMarkerLocs := Player.AuxVarGetFlt "*FamiliarMarkerLocs"
    if eval rMarkers && rWorld && !iInterior && (rWorld != rMarkerWorld || fSession != fMarkerSession || iLocsDiscovered > iMarkerLocs)
        Player.AuxVarSetRef "*FamiliarMarkerWorld" rWorld
        Player.AuxVarSetFlt "*FamiliarMarkerSession" fSession
        Player.AuxVarSetFlt "*FamiliarMarkerLocs" iLocsDiscovered
        Call rMarkers rWorld fSession iLocsDiscovered
    endif

    let sOut := sv_Construct "STATE|connected%rSESSION|%.0f%r", fSession
    let sOut += sv_Construct "PLAYER|%.0f|%.0f|%g|%.0f|%.0f|%.0f|%.0f|%g|%g|%g|%g|%g|%.2f|%g|%g|%g%r", fHP, fMaxHP, iLevel, fRads, fCarry, fMaxCarry, fKarma, iCaps, iInCombat, iSneaking, iMenu, iInterior, fHour, iQuestsDone, iKills, iHardcore
    let sOut += sv_Construct "POS|%.1f|%.1f|%.1f%rLOCS|%g%r", fX, fY, fZ, iLocsDiscovered

    if rCell
        let sOut += sv_Construct "CELL|%n%r", rCell
    endif
    if rWorld
        let sOut += sv_Construct "WORLD|%n%rWORLD_ID|%i%r", rWorld, rWorld
    endif
    if rQuest
        let sOut += sv_Construct "QUEST|%n%r", rQuest
    endif
    if rWeapon
        let sOut += sv_Construct "WEAPON|%n%r", rWeapon
    endif
    if rRadio
        let sOut += sv_Construct "RADIO|%n%r", rRadio
    endif
    if rCrosshair
        let sOut += sv_Construct "CROSSHAIR|%n%r", rCrosshair
    endif

    let fV1 := Player.GetAV Strength
    let fV2 := Player.GetAV Perception
    let fV3 := Player.GetAV Endurance
    let fV4 := Player.GetAV Charisma
    let fV5 := Player.GetAV Intelligence
    let fV6 := Player.GetAV Agility
    let fV7 := Player.GetAV Luck
    let sOut += sv_Construct "SPECIAL|%.0f|%.0f|%.0f|%.0f|%.0f|%.0f|%.0f%r", fV1, fV2, fV3, fV4, fV5, fV6, fV7

    let fV1 := Player.GetAV Barter
    let fV2 := Player.GetAV EnergyWeapons
    let fV3 := Player.GetAV Explosives
    let fV4 := Player.GetAV Guns
    let fV5 := Player.GetAV Lockpick
    let fV6 := Player.GetAV Medicine
    let fV7 := Player.GetAV MeleeWeapons
    let sOut += sv_Construct "SKILLS|%.0f|%.0f|%.0f|%.0f|%.0f|%.0f|%.0f", fV1, fV2, fV3, fV4, fV5, fV6, fV7

    let fV1 := Player.GetAV Repair
    let fV2 := Player.GetAV Science
    let fV3 := Player.GetAV Sneak
    let fV4 := Player.GetAV Speech
    let fV5 := Player.GetAV Survival
    let fV6 := Player.GetAV Unarmed
    let sOut += sv_Construct "|%.0f|%.0f|%.0f|%.0f|%.0f|%.0f%r", fV1, fV2, fV3, fV4, fV5, fV6

    let aMates := GetTeammates
    foreach aEntry <- aMates
        let rMate := *aEntry
        if eval !(rMate)
            continue
        endif
        let fV1 := rMate.GetAV Health
        let fV2 := rMate.GetBaseAV Health
        let fV3 := rMate.IsInCombat
        let fV4 := rMate.GetDead
        let sLine := sv_Construct "PARTY|%n|%.0f|%.0f|%.0f|%.0f%r", rMate, fV1, fV2, fV3, fV4
        let sOut += sLine
    loop

    let aReps := GetLoadedTypeArray 104
    foreach aEntry <- aReps
        let rRep := *aEntry
        if eval !(rRep)
            continue
        endif
        let fFamePct := GetReputationPct rRep 1
        let fInfamyPct := GetReputationPct rRep 0
        if (fFamePct <= 0) && (fInfamyPct <= 0)
            continue
        endif
        let sLine := sv_Construct "FACTION|%n|%.2f|%.2f%r", rRep, fFamePct, fInfamyPct
        let sOut += sLine
    loop

    let sOut += sv_Construct "END%r"
    WriteStringToFile "{telemetry_filename}" 0 "%z" sOut
end
"""

_MARKERS_UDF_TEMPLATE = """\
; Refresh the marker snapshot only after a worldspace or discovery change.
begin function {{ref rWorld, float fSession, int iLocsDiscovered}}
    ref rPersist
    ref rMarkerBase
    ref rRef
    ref rBase
    array_var aStatics
    array_var aEntry
    string_var sName
    string_var sOut
    int iVis
    int iType
    int iDisabled
    int iWritten
    float fX
    float fY

    let sOut := sv_Construct "WORLD|%n%rWORLD_ID|%i%rSESSION|%.0f%rLOCS|%g%r", rWorld, rWorld, fSession, iLocsDiscovered
    let iWritten := WriteStringToFile "{markers_filename}" 0 "%z" sOut
    if eval !iWritten
        return
    endif
    let rPersist := GetWorldspacePersistentCell rWorld
    if eval !rPersist
        return
    endif
    let aStatics := GetRefsInCell rPersist {static_form_type}
    let rMarkerBase := BuildRef 0 {marker_base_form_id}
    foreach aEntry <- aStatics
        let rRef := *aEntry
        if eval !rRef
            continue
        endif
        let rBase := rRef.GetBaseObject
        if rBase != rMarkerBase
            continue
        endif
        let iDisabled := rRef.GetDisabled
        if iDisabled
            continue
        endif
        let sName := rRef.GetMapMarkerName
        let iVis := rRef.GetMapMarkerVisible
        let iType := rRef.GetMapMarkerType
        let fX := rRef.GetPos X
        let fY := rRef.GetPos Y
        let sOut := sv_Construct "MARKER|%z|%g|%.1f|%.1f|%g%r", sName, iVis, fX, fY, iType
        let iWritten := WriteStringToFile "{markers_filename}" 1 "%z" sOut
        if eval !iWritten
            return
        endif
    loop
    let sOut := sv_Construct "END%r"
    WriteStringToFile "{markers_filename}" 1 "%z" sOut
end
"""

_ONADD_UDF_TEMPLATE = """\
; Familiar OnAdd item-discovery UDF (compiled via CompileScript).
begin function {{ref rItem, ref rContainer}}
    int iVal
    int iType
    string_var sLine
    if rContainer != Player
        return
    endif
    if eval !(rItem)
        return
    endif
    let iVal := rItem.GetValueAlt
    if iVal < {big_item_min_value}
        return
    endif
    let iType := GetType rItem
    let sLine := sv_Construct "PICKUP|%n|%g|%g%r", rItem, iVal, iType
    WriteStringToFile "{events_filename}" 1 "%z" sLine
end
"""


def _check_sizes(files: dict[str, str]) -> dict[str, str]:
    for name, content in files.items():
        size = len(content.replace("\n", "\r\n").encode("utf-8"))
        if size > MAX_SCRIPT_BYTES:
            raise ValueError(f"{name} exceeds 16384-byte limit ({size} bytes)")
    return files


def render_scripts(
    *,
    telemetry_filename: str | None = None,
    loop_frame_delay: int | None = None,
) -> dict[str, str]:
    paths_data = load_data("familiar_fnv", "paths").value
    rules_data = load_data("familiar_fnv", "rules").value
    t_file = telemetry_filename or paths_data["telemetry_filename"]
    delay = loop_frame_delay if loop_frame_delay is not None else rules_data["loop_frame_delay"]
    disconnect = _DISCONNECT_TEMPLATE.format(telemetry_filename=t_file)
    return _check_sizes(
        {
            "ln_familiar.txt": _LN_TEMPLATE.format(loop_frame_delay=int(delay)),
            "gr_familiar.txt": _GR_TEMPLATE,
            "xm_familiar.txt": disconnect,
            "gx_familiar.txt": disconnect,
        }
    )


def render_udfs(
    *,
    telemetry_filename: str | None = None,
    events_filename: str | None = None,
    big_item_min_value: int | None = None,
) -> dict[str, str]:
    paths_data = load_data("familiar_fnv", "paths").value
    rules_data = load_data("familiar_fnv", "rules").value
    markers_data = load_data("familiar_fnv", "markers").value
    t_file = telemetry_filename or paths_data["telemetry_filename"]
    e_file = events_filename or paths_data["events_filename"]
    min_val = (
        big_item_min_value if big_item_min_value is not None else rules_data["big_item_min_value"]
    )
    return _check_sizes(
        {
            "familiar_tick.txt": _TICK_UDF_TEMPLATE.format(telemetry_filename=t_file),
            "familiar_markers.txt": _MARKERS_UDF_TEMPLATE.format_map(markers_data),
            "familiar_onadd.txt": _ONADD_UDF_TEMPLATE.format(
                events_filename=e_file,
                big_item_min_value=int(min_val),
            ),
        }
    )


def _backup_existing(target: Path, stamp: str) -> Path | None:
    if not target.is_file():
        return None
    backup = target.with_name(f"{target.name}.bak-{stamp}")
    if backup.exists():
        return None
    shutil.copy2(target, backup)
    return backup


def _write_group(
    directory: Path, files: dict[str, str], stamp: str
) -> tuple[list[Path], list[Path]]:
    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    backups: list[Path] = []
    for filename, content in files.items():
        target = directory / filename
        backup = _backup_existing(target, stamp)
        if backup:
            backups.append(backup)
        target.write_text(content, encoding="utf-8", newline="\r\n")
        written.append(target)
    return written, backups


def install_scripts(
    scripts_dir: Path,
    udf_dir: Path | None = None,
    *,
    telemetry_filename: str | None = None,
    events_filename: str | None = None,
    loop_frame_delay: int | None = None,
    big_item_min_value: int | None = None,
) -> tuple[list[Path], list[Path]]:
    stamp = datetime.now(UTC).strftime("%Y%m%d")
    target_udf_dir = udf_dir or (scripts_dir.parent.parent / "user_defined_functions")
    w1, b1 = _write_group(
        scripts_dir,
        render_scripts(telemetry_filename=telemetry_filename, loop_frame_delay=loop_frame_delay),
        stamp,
    )
    w2, b2 = _write_group(
        target_udf_dir,
        render_udfs(
            telemetry_filename=telemetry_filename,
            events_filename=events_filename,
            big_item_min_value=big_item_min_value,
        ),
        stamp,
    )
    return [*w1, *w2], [*b1, *b2]
