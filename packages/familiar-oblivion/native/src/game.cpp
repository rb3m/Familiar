#include "game.h"
#include "snapshot.h"

#include <OBSE/OBSE.h>
#include <RE/Oblivion.h>

#include <algorithm>
#include <string>
#include <string_view>

namespace familiar {
namespace {

// Classic Oblivion actor value order. CommonLibOB64's ActorValue::Index enum only names
// Strength..Luck (0..7) and lists Magicka as 8, which contradicts classic Oblivion where
// Health = 8, Magicka = 9, Fatigue = 10. Verify against a live game: if the pools read
// shifted by one, change these three constants.
constexpr std::int32_t first_attribute = 0;  // Strength; Luck is first_attribute + 7
constexpr std::int32_t health_value = 8;
constexpr std::int32_t magicka_value = 9;
constexpr std::int32_t fatigue_value = 10;
constexpr std::int32_t first_skill = 12;  // Armorer; Speechcraft is first_skill + 20

constexpr RE::TESFormID gold_form_id = 0x0000000F;  // Oblivion.esm Gold001

// UNVERIFIED indices into PlayerCharacter::miscStats[28]; CommonLibOB64 does not name
// them. Probe a live game (e.g. shut a gate and finish a quest) and adjust.
constexpr std::size_t gates_shut_stat = 26;
constexpr std::size_t quests_completed_stat = 27;
constexpr std::size_t murders_stat = 11;

constexpr std::uint8_t interior_cell_flag = 0x01;  // TESObjectCELL::cellFlags, CELL DATA "Interior"

RE::ActorValue::Index actor_value(std::int32_t index)
{
    return static_cast<RE::ActorValue::Index>(index);
}

// PlayerCharacter::healthModifier and friends hold accumulated damage (<= 0), which
// GetActorFloatValue already includes. NEEDS LIVE VERIFICATION: if GetActorFloatValue
// turns out to return the undamaged maximum, current = maximum + modifier instead.
Pool read_pool(RE::PlayerCharacter& player, std::int32_t value, float damage)
{
    const float current = player.GetActorFloatValue(actor_value(value));
    return {.current = current, .maximum = std::max(current, current - damage)};
}

std::string name_of(const RE::BSString& name)
{
    return name.empty() ? std::string{} : std::string(name.c_str());
}

std::string form_full_name(RE::TESForm* form, const RE::BSString& fallback)
{
    if (form) {
        if (const char* resolved = RE::TESFullName::GetFullName(form); resolved && *resolved) {
            return std::string(resolved);
        }
    }
    return name_of(fallback);
}

std::string cell_name(RE::TESObjectCELL* cell)
{
    return cell ? form_full_name(cell, cell->fullName) : std::string{};
}

std::string world_name(RE::PlayerCharacter& player)
{
    if (!player.parentCell) {
        return {};
    }
    auto* world = player.GetWorldSpace();
    return world ? form_full_name(world, world->fullName) : std::string{};
}

// TESRegion has no full name in CommonLibOB64, so the editor ID is reported.
std::string region_name(RE::PlayerCharacter& player)
{
    const char* editor_id = player.occupiedRegion ? player.occupiedRegion->GetFormEditorID() : nullptr;
    return editor_id ? std::string(editor_id) : std::string{};
}

std::int64_t gold_of(RE::PlayerCharacter& player)
{
    auto* gold = RE::TESForm::LookupByID<RE::TESBoundObject>(gold_form_id);
    return gold ? player.GetItemCountInContainer(gold) : 0;
}

std::string_view menu_class_name(RE::MENU_CLASS menu_class)
{
    switch (menu_class) {
        case RE::MENU_CLASS::kConsoleMenu: return "ConsoleMenu";
        case RE::MENU_CLASS::kMessageMenu: return "MessageMenu";
        case RE::MENU_CLASS::kInventoryMenu: return "InventoryMenu";
        case RE::MENU_CLASS::kStatsMenu: return "StatsMenu";
        case RE::MENU_CLASS::kHUDMainMenu: return "HUDMainMenu";
        case RE::MENU_CLASS::kLoadingMenu: return "LoadingMenu";
        case RE::MENU_CLASS::kContainerMenu: return "ContainerMenu";
        case RE::MENU_CLASS::kDialogMenu: return "DialogMenu";
        case RE::MENU_CLASS::kGenericMenu: return "GenericMenu";
        case RE::MENU_CLASS::kSleepWaitMenu: return "SleepWaitMenu";
        case RE::MENU_CLASS::kPauseMenu: return "PauseMenu";
        case RE::MENU_CLASS::kLockPickMenu: return "LockPickMenu";
        case RE::MENU_CLASS::kOptionsMenu: return "OptionsMenu";
        case RE::MENU_CLASS::kQuantityMenu: return "QuantityMenu";
        case RE::MENU_CLASS::kMagicMenu: return "MagicMenu";
        case RE::MENU_CLASS::kMapMenu: return "MapMenu";
        case RE::MENU_CLASS::kNegotiateMenu: return "NegotiateMenu";
        case RE::MENU_CLASS::kBookMenu: return "BookMenu";
        case RE::MENU_CLASS::kLevelUpMenu: return "LevelUpMenu";
        case RE::MENU_CLASS::kTrainingMenu: return "TrainingMenu";
        case RE::MENU_CLASS::kBirthSignMenu: return "BirthSignMenu";
        case RE::MENU_CLASS::kClassMenu: return "ClassMenu";
        case RE::MENU_CLASS::kSkillsMenu: return "SkillsMenu";
        case RE::MENU_CLASS::kPersuasionMenu: return "PersuasionMenu";
        case RE::MENU_CLASS::kRepairMenu: return "RepairMenu";
        case RE::MENU_CLASS::kRaceSexMenu: return "RaceSexMenu";
        case RE::MENU_CLASS::kSpellPurchaseMenu: return "SpellPurchaseMenu";
        case RE::MENU_CLASS::kLoadMenu: return "LoadMenu";
        case RE::MENU_CLASS::kSaveMenu: return "SaveMenu";
        case RE::MENU_CLASS::kAlchemyMenu: return "AlchemyMenu";
        case RE::MENU_CLASS::kSpellMakingMenu: return "SpellMakingMenu";
        case RE::MENU_CLASS::kEnchantmentMenu: return "EnchantmentMenu";
        case RE::MENU_CLASS::kMainMenu: return "MainMenu";
        case RE::MENU_CLASS::kCreditsMenu: return "CreditsMenu";
        case RE::MENU_CLASS::kSigilStoneMenu: return "SigilStoneMenu";
        case RE::MENU_CLASS::kRechargeMenu: return "RechargeMenu";
        case RE::MENU_CLASS::kTextEditMenu: return "TextEditMenu";
        default: return {};
    }
}

void push_unique_menu(Snapshot& snapshot, std::string_view name)
{
    if (name.empty()) {
        return;
    }
    if (std::ranges::find(snapshot.menus, name) == snapshot.menus.end()) {
        snapshot.menus.emplace_back(name);
    }
}

void read_menus(Snapshot& snapshot)
{
    const auto* interface_manager = RE::InterfaceManager::GetInstance(false, false);
    if (!interface_manager) {
        return;
    }
    snapshot.menu_mode = interface_manager->menuMode;
    if (const auto* top = interface_manager->topMenu) {
        push_unique_menu(snapshot, menu_class_name(top->menuClass.get()));
        if (top->tileMenu) {
            push_unique_menu(snapshot, name_of(top->tileMenu->name));
        }
    }
    for (std::int32_t raw_id : interface_manager->enterStack) {
        if (raw_id == 0) {
            continue;
        }
        push_unique_menu(snapshot, menu_class_name(static_cast<RE::MENU_CLASS>(raw_id)));
    }
}

void read_attributes(RE::PlayerCharacter& player, Snapshot& snapshot)
{
    for (std::size_t i = 0; i < snapshot.attributes.size(); ++i) {
        snapshot.attributes[i] = player.GetActorValue(actor_value(first_attribute + static_cast<std::int32_t>(i)));
    }
    for (std::size_t i = 0; i < snapshot.skills.size(); ++i) {
        snapshot.skills[i] = player.GetActorFloatValue(actor_value(first_skill + static_cast<std::int32_t>(i)));
    }
}

void read_stats(RE::PlayerCharacter& player, Snapshot& snapshot)
{
    if (const auto* calendar = RE::Calendar::GetSingleton()) {
        snapshot.game_hour = calendar->GetHour();
        snapshot.days_passed = static_cast<std::uint32_t>(std::max(0.0f, calendar->GetDaysPassed()));
    }
    snapshot.oblivion_gates_shut = player.miscStats[gates_shut_stat];
    snapshot.quests_completed = player.miscStats[quests_completed_stat];
    snapshot.murders = player.miscStats[murders_stat];
}

}  // namespace

bool read_game(Snapshot& snapshot)
{
    auto* player = RE::PlayerCharacter::GetSingleton();
    if (!player || !player->parentCell) {
        return false;
    }

    snapshot.connected = true;
    snapshot.health = read_pool(*player, health_value, player->healthModifier);
    snapshot.magicka = read_pool(*player, magicka_value, player->magickaModifier);
    snapshot.fatigue = read_pool(*player, fatigue_value, player->fatigueModifier);
    snapshot.level = static_cast<unsigned>(std::max<std::int16_t>(0, player->GetLevel()));
    snapshot.gold = gold_of(*player);
    snapshot.in_combat = player->numberActorsInCombat > 0;
    // NEEDS LIVE VERIFICATION: assumes secondSneaking is non-zero only while sneaking.
    snapshot.sneaking = player->secondSneaking > 0.0f;
    snapshot.interior = (player->parentCell->cellFlags & interior_cell_flag) != 0;
    snapshot.fame = player->pcFame;
    snapshot.infamy = player->pcInfamy;
    snapshot.bounty = static_cast<std::int32_t>(player->GetCrimeGold());
    snapshot.ready_to_level = player->readyToLevelUp;
    snapshot.in_se_world = player->inSEWorld;
    snapshot.over_encumbered = player->IsOverEncumbered();
    snapshot.riding_horse = player->GetHorse() != nullptr;
    snapshot.sleeping = player->isSleeping;

    read_menus(snapshot);
    snapshot.cell = cell_name(player->parentCell);
    snapshot.world = world_name(*player);
    snapshot.region = region_name(*player);
    snapshot.position = {player->data.location.x, player->data.location.y, player->data.location.z};
    read_attributes(*player, snapshot);
    read_stats(*player, snapshot);
    return true;
}

}  // namespace familiar
