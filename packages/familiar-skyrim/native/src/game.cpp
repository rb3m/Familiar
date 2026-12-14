#include "game.h"
#include "snapshot.h"

#include "skse64/GameData.h"
#include "skse64/GameExtraData.h"
#include "skse64/GameForms.h"
#include "skse64/GameMenus.h"
#include "skse64/GameObjects.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdio>
#include <functional>
#include <mutex>
#include <set>
#include <string_view>
#include <utility>

namespace familiar {
namespace {

constexpr UInt32 gold_form_id = 0x0000000f;  // Skyrim.esm Gold001
constexpr UInt32 game_hour_form_id = 0x00000038;  // Skyrim.esm GameHour
constexpr UInt16 interior_cell = 1;          // CELL DATA flag, TESObjectCELL::unk040
constexpr std::string_view main_menu = "Main Menu";

static_assert(offsetof(TESObjectCELL, unk040) == 0x40);
static_assert(offsetof(TESObjectCELL, unk048) == 0x48);

std::string utf8_name(const char* name)
{
    if (name == nullptr || *name == '\0') {
        return {};
    }
    if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, name, -1, nullptr, 0) > 0) {
        return name;
    }

    // SSE text can also come from a Windows-1252 string table.
    const int wide_size = MultiByteToWideChar(1252, 0, name, -1, nullptr, 0);
    if (wide_size <= 0) {
        return {};
    }
    std::wstring wide(wide_size, L'\0');
    if (MultiByteToWideChar(1252, 0, name, -1, wide.data(), wide_size) == 0) {
        return {};
    }
    const int size = WideCharToMultiByte(CP_UTF8, 0, wide.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (size <= 0) {
        return {};
    }
    std::string utf8(size, '\0');
    if (WideCharToMultiByte(CP_UTF8, 0, wide.c_str(), -1, utf8.data(), size, nullptr, nullptr) == 0) {
        return {};
    }
    utf8.pop_back();
    return utf8;
}

class OpenMenus final : public BSTEventSink<MenuOpenCloseEvent> {
public:
    void (*on_main_menu)() noexcept{};

    EventResult ReceiveEvent(MenuOpenCloseEvent* event, EventDispatcher<MenuOpenCloseEvent>*)
        noexcept override
    {
        if (event == nullptr || event->menuName.data == nullptr) {
            return kEvent_Continue;
        }
        const char* name = event->menuName.data;
        if (event->opening && name == main_menu) {
            on_main_menu();
        }
        try {
            auto text = utf8_name(name);
            std::lock_guard lock(mutex_);
            if (event->opening) {
                names_.insert(std::move(text));
            } else {
                names_.erase(text);
            }
        } catch (...) {
            log_error("Could not track a menu event");
        }
        return kEvent_Continue;
    }

    bool copy_gameplay_names(std::vector<std::string>& names)
    {
        std::lock_guard lock(mutex_);
        if (names_.contains(main_menu)) {
            return false;
        }
        names.assign(names_.begin(), names_.end());
        return true;
    }

private:
    std::mutex mutex_;
    std::set<std::string, std::less<>> names_;
};

OpenMenus open_menus;

std::int64_t base_gold(const PlayerCharacter& player, const TESForm* gold)
{
    if (!player.baseForm || player.baseForm->formType != kFormType_NPC) {
        return 0;
    }
    const auto& container = static_cast<const TESNPC*>(player.baseForm)->container;
    std::int64_t count = 0;
    for (UInt32 i = 0; i < container.numEntries; ++i) {
        const auto* entry = container.entries[i];
        if (entry && entry->form == gold) {
            count += entry->count;
        }
    }
    return count;
}

// The caller holds the extra list's read lock while using the returned entry.
const BSExtraData* find_extra(const BaseExtraList& extra, UInt32 type)
{
    for (auto* item = extra.m_data; item; item = item->next) {
        if (item->GetType() == type) {
            return item;
        }
    }
    return nullptr;
}

std::int64_t read_gold(PlayerCharacter& player)
{
    const auto* gold = LookupFormByID(gold_form_id);
    if (gold == nullptr) {
        return 0;
    }

    const auto count = base_gold(player, gold);
    BSReadLocker lock(&player.extraData.m_lock);
    const auto* changes = static_cast<const ExtraContainerChanges*>(
        find_extra(player.extraData, kExtraData_ContainerChanges));
    if (!changes || !changes->data || !changes->data->objList) {
        return count;
    }
    for (auto it = changes->data->objList->Begin(); !it.End(); ++it) {
        const auto* entry = it.Get();
        if (entry && entry->type == gold) {
            return std::max<std::int64_t>(0, count + entry->countDelta);
        }
    }
    return count;
}

std::string cell_location(TESObjectCELL& cell)
{
    BSReadLocker lock(&cell.unk048.m_lock);
    const auto* extra = static_cast<const ExtraLocation*>(find_extra(cell.unk048, kExtraData_Location));
    return extra && extra->location ? utf8_name(extra->location->fullName.name.data) : std::string{};
}

float read_game_hour()
{
    const auto* form = LookupFormByID(game_hour_form_id);
    if (!form || form->formType != kFormType_Global) {
        return 0;
    }

    // SKSE 2.3.1 declares the global's float value as raw bits at 0x34.
    return std::clamp(std::bit_cast<float>(static_cast<const TESGlobal*>(form)->unk34),
                      0.0f, 24.0f);
}

enum ActorValueSlot { health, magicka, stamina, dragon_souls, first_skill };

constexpr std::array actor_value_names{
    "Health", "Magicka", "Stamina", "DragonSouls",
    "OneHanded", "TwoHanded", "Marksman", "Block", "Smithing", "HeavyArmor", "LightArmor",
    "Pickpocket", "Lockpicking", "Sneak", "Alchemy", "Speechcraft", "Alteration",
    "Conjuration", "Destruction", "Illusion", "Restoration", "Enchanting",
};
static_assert(actor_value_names.size() == first_skill + std::tuple_size_v<decltype(Snapshot::skills)>);

bool is_valid_actor_value(UInt32 id)
{
    // SKSE returns 255 when a name fails to resolve.
    return id < ActorValueList::kNumActorValues;
}

// The owner is a game subobject with a game-provided vtable.
void read_actor_values(ActorValueOwner& values, Snapshot& snapshot)
{
    // The first gameplay sample runs on the game thread after a load or new game.
    static const auto ids = [] {
        std::array<UInt32, actor_value_names.size()> resolved{};
        for (std::size_t i = 0; i < resolved.size(); ++i) {
            const char* name = actor_value_names[i];
            resolved[i] = ActorValueList::ResolveActorValueByName(name);
            if (!is_valid_actor_value(resolved[i])) {
                char message[128];
                std::snprintf(message, sizeof(message), "Could not resolve actor value %s", name);
                log_error(message);
            }
        }
        return resolved;
    }();

    const auto pool = [&values](UInt32 id) {
        return is_valid_actor_value(id) ? Pool{values.GetCurrent(id), values.GetMaximum(id)} : Pool{};
    };
    const auto current = [&values](UInt32 id) {
        return is_valid_actor_value(id) ? values.GetCurrent(id) : 0.0f;
    };
    snapshot.health = pool(ids[health]);
    snapshot.magicka = pool(ids[magicka]);
    snapshot.stamina = pool(ids[stamina]);
    snapshot.dragon_souls = current(ids[dragon_souls]);
    for (std::size_t i = 0; i < snapshot.skills.size(); ++i) {
        snapshot.skills[i] = current(ids[first_skill + i]);
    }
}

}  // namespace

void observe_menus(void (*on_main_menu)() noexcept)
{
    if (open_menus.on_main_menu != nullptr) {
        return;
    }
    auto* manager = MenuManager::GetSingleton();
    if (manager == nullptr) {
        return;
    }
    open_menus.on_main_menu = on_main_menu;
    manager->MenuOpenCloseEventDispatcher()->AddEventSink(&open_menus);
}

void read_game(Snapshot& snapshot)
{
    auto* player = *g_thePlayer;
    if (player == nullptr || player->parentCell == nullptr) {
        return;
    }
    if (!open_menus.copy_gameplay_names(snapshot.menus)) {
        return;
    }

    snapshot.connected = true;
    read_actor_values(player->actorValueOwner, snapshot);
    snapshot.level = CALL_MEMBER_FN(player, GetLevel)();
    snapshot.gold = read_gold(*player);
    snapshot.in_combat = player->IsInCombat();
    snapshot.sneaking = (player->actorState.flags04 & ActorState::kState_Sneaking) != 0;
    snapshot.game_hour = read_game_hour();
    snapshot.position = {player->pos.x, player->pos.y, player->pos.z};

    auto& cell = *player->parentCell;
    snapshot.interior = (cell.unk040 & interior_cell) != 0;
    snapshot.cell = utf8_name(cell.fullName.name.data);
    if (!snapshot.interior) {
        const auto* world = CALL_MEMBER_FN(player, GetWorldspace)();
        if (world) {
            snapshot.world = utf8_name(world->fullName.name.data);
        }
    }
    snapshot.location = cell_location(cell);
}

}  // namespace familiar
