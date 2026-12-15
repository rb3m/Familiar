cmake_minimum_required(VERSION 3.24)
project(FamiliarTelemetry LANGUAGES CXX)

add_library(formatter STATIC src/snapshot.cpp)
target_include_directories(formatter PUBLIC src)
target_compile_features(formatter PUBLIC cxx_std_23)

set(skse "${CMAKE_CURRENT_SOURCE_DIR}/.deps/skse64")
# Compile just the required definitions from upstream. The full
# files contain MSVC-specific code and references to unrelated game symbols.
function(read_skse_definition output source pattern)
    set(path "${skse}/skse64/${source}")
    set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${path}")
    file(READ "${path}" contents)
    string(REGEX MATCH "${pattern}" definition "${contents}")
    if(definition STREQUAL "")
        message(FATAL_ERROR "Could not find ${output} in SKSE's ${source}")
    endif()
    set("${output}" "${definition}" PARENT_SCOPE)
endfunction()

read_skse_definition(lookup_form GameForms.cpp
    "(^|\n)RelocAddr[^\n]*[ \t]LookupFormByID[ \t]*[(][^\n;]*[)]"
)
read_skse_definition(lookup_actor_value GameData.cpp
    "(^|\n)RelocAddr[^\n]*[ \t]LookupActorValueByName[ \t]*[(][^\n;]*[)]"
)
read_skse_definition(resolve_actor_value GameData.cpp
    "(^|\n)UInt32[ \t]+ActorValueList::ResolveActorValueByName[(][^\n]*\n[{][^}]*[}]"
)
read_skse_definition(description_get GameFormComponents.h
    "DEFINE_MEMBER_FN[(]Get,[ \t]*void,[ \t]*0x[0-9a-fA-F]+,[ \t]*BSString[^\n;]*fieldType[)]"
)
string(REGEX MATCH "0x[0-9a-fA-F]+" description_get_rva "${description_get}")
read_skse_definition(bsstring_destructor GameTypes.cpp
    "(^|\n)BSString::~BSString[(][^\n]*\n[{][^}]*[}][^}]*[}]"
)
read_skse_definition(bsstring_get GameTypes.cpp
    "(^|\n)const char[^\n]*BSString::Get[(][^\n]*\n[{][^}]*[}]"
)
read_skse_definition(book_sanitized_type GameObjects.cpp
    "(^|\n)UInt32[ \t]+TESObjectBOOK::Data::GetSanitizedType[(][^\n]*\n[{][^}]*[}]"
)
set(skse_lookups "${CMAKE_CURRENT_BINARY_DIR}/skse_lookups.cpp")
file(CONFIGURE OUTPUT "${skse_lookups}" CONTENT [=[
#include "skse64/GameData.h"
#include "skse64/GameForms.h"
#include "skse64/GameObjects.h"
@lookup_form@;
@lookup_actor_value@;
@resolve_actor_value@
@bsstring_destructor@
@bsstring_get@
@book_sanitized_type@

namespace familiar {
void get_description(TESDescription& description, BSString& text, TESForm& parent, UInt32 field_type)
{
    static RelocAddr<void (*)(TESDescription*, BSString*, TESForm*, UInt32)> get(@description_get_rva@);
    get(&description, &text, &parent, field_type);
}
}
]=] @ONLY
)

add_library(FamiliarTelemetry SHARED
    src/plugin.cpp
    src/game.cpp
    src/address_library.cpp
    "${skse}/skse64/GameAPI.cpp"
    "${skse_lookups}"
    "${skse}/skse64_common/Relocation.cpp"
)
target_compile_definitions(FamiliarTelemetry PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
target_include_directories(FamiliarTelemetry SYSTEM PRIVATE "${skse}" "${CMAKE_CURRENT_SOURCE_DIR}/.deps/common")
target_compile_options(FamiliarTelemetry PRIVATE
    /FIcommon/IPrefix.h /Gy /Gw /clang:-Wno-invalid-offsetof
)
target_link_options(FamiliarTelemetry PRIVATE /OPT:REF)
target_link_libraries(FamiliarTelemetry PRIVATE formatter shell32)

add_executable(formatter_test tests/formatter.cpp)
target_link_libraries(formatter_test PRIVATE formatter)
