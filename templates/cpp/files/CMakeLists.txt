cmake_minimum_required(VERSION 3.25)
project({{ident}} LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_C_STANDARD 17)

if(CMAKE_CXX_COMPILER_ID MATCHES "Clang|GNU")
    add_compile_options(-Wall -Wextra -Wpedantic)
endif()

# The code, as a library the program and the tests both link
add_library({{ident}}_lib src/{{ident}}.cpp)
target_include_directories({{ident}}_lib PUBLIC src)

add_executable({{ident}} src/main.cpp)
target_link_libraries({{ident}} PRIVATE {{ident}}_lib)

enable_testing()
add_executable({{ident}}_test tests/{{ident}}_test.cpp)
target_link_libraries({{ident}}_test PRIVATE {{ident}}_lib)
add_test(NAME {{ident}}_test COMMAND {{ident}}_test)
