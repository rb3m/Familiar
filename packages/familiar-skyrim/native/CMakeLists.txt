cmake_minimum_required(VERSION 3.24)
project(FamiliarTelemetry LANGUAGES CXX)

add_library(formatter STATIC src/snapshot.cpp)
target_include_directories(formatter PUBLIC src)
target_compile_features(formatter PUBLIC cxx_std_23)

set(skse "${CMAKE_CURRENT_SOURCE_DIR}/.deps/skse64")
add_library(FamiliarTelemetry SHARED
    src/plugin.cpp
    src/game.cpp
    "${skse}/skse64/GameAPI.cpp"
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
