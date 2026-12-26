# As 86Box asks for it: by pkg-config, which has to name what the static library links itself.
cmake_minimum_required(VERSION 3.20)
project(corpus-fluidsynth LANGUAGES CXX)

find_package(PkgConfig REQUIRED)
pkg_check_modules(FLUIDSYNTH REQUIRED IMPORTED_TARGET fluidsynth)

add_executable(corpus-fluidsynth main.cpp)
target_link_libraries(corpus-fluidsynth PRIVATE PkgConfig::FLUIDSYNTH)
