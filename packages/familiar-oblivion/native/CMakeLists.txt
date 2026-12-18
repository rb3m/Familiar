cmake_minimum_required(VERSION 3.24)
project(FamiliarTelemetry LANGUAGES CXX)

add_library(formatter STATIC src/snapshot.cpp)
target_include_directories(formatter PUBLIC src)
target_compile_features(formatter PUBLIC cxx_std_23)

add_executable(formatter_test tests/formatter.cpp)
target_link_libraries(formatter_test PRIVATE formatter)

# spdlog: std::format backend, narrow log file names (OBSE/API.cpp passes std::string paths).
set(SPDLOG_USE_STD_FORMAT ON CACHE BOOL "" FORCE)
set(SPDLOG_WCHAR_SUPPORT ON CACHE BOOL "" FORCE)
set(SPDLOG_WCHAR_FILENAMES OFF CACHE BOOL "" FORCE)
set(SPDLOG_BUILD_SHARED OFF CACHE BOOL "" FORCE)
set(SPDLOG_BUILD_EXAMPLE OFF CACHE BOOL "" FORCE)
set(SPDLOG_BUILD_TESTS OFF CACHE BOOL "" FORCE)
add_subdirectory(.deps/spdlog EXCLUDE_FROM_ALL)

set(commonlib "${CMAKE_CURRENT_SOURCE_DIR}/.deps/commonlibob64")
set(commonlib_shared "${commonlib}/lib/commonlib-shared")

# Upstream builds with xmake; commonlib-shared's own CMakeLists wants an installed spdlog
# package, so both libraries are assembled here from their source lists.
include("${commonlib_shared}/res/cmake/sourcelist.cmake")
list(FILTER SOURCES INCLUDE REGEX "[.]cpp$")
list(TRANSFORM SOURCES PREPEND "${commonlib_shared}/")

# Flags shared by both CommonLib libraries and the plugin that consumes their headers.
set(commonlib_options
    /EHsc /permissive- /wd4200 /wd4201 /wd4324
    /clang:-Wno-undefined-bool-conversion
    /clang:-Wno-invalid-offsetof
    /clang:-Wno-inconsistent-missing-override
)

add_library(commonlib_shared STATIC ${SOURCES})
target_include_directories(commonlib_shared PUBLIC "${commonlib_shared}/include")
target_compile_features(commonlib_shared PUBLIC cxx_std_23)
target_compile_options(commonlib_shared PUBLIC ${commonlib_options})
target_precompile_headers(commonlib_shared PRIVATE "${commonlib_shared}/src/REX/PCH.h")
target_link_libraries(commonlib_shared PUBLIC spdlog::spdlog
    advapi32 bcrypt d3d11 d3dcompiler dbghelp dxgi ole32 shell32 user32 version ws2_32)

file(GLOB_RECURSE commonlibob64_sources CONFIGURE_DEPENDS "${commonlib}/src/*.cpp")
add_library(commonlibob64 STATIC ${commonlibob64_sources})
target_include_directories(commonlibob64 PUBLIC "${commonlib}/include")
target_precompile_headers(commonlibob64 PRIVATE "${commonlib}/include/OBSE/Impl/PCH.h")
target_link_libraries(commonlibob64 PUBLIC commonlib_shared)

add_library(FamiliarTelemetry SHARED src/plugin.cpp src/game.cpp)
target_compile_definitions(FamiliarTelemetry PRIVATE WIN32_LEAN_AND_MEAN NOMINMAX)
target_link_options(FamiliarTelemetry PRIVATE /OPT:REF)
target_link_libraries(FamiliarTelemetry PRIVATE formatter commonlibob64)
