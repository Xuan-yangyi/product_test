cmake_minimum_required(VERSION 3.16)
project(product_test_console VERSION 0.1 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt5 5.12 REQUIRED COMPONENTS Widgets Network)
find_package(PkgConfig REQUIRED)
pkg_check_modules(LIBDRM REQUIRED libdrm)

add_executable(product-test-console
    main.cpp
    api_client.cpp
    main_window.cpp
    drm_video.cpp
)

target_include_directories(product-test-console PRIVATE
    ${LIBDRM_INCLUDE_DIRS}
)

target_link_libraries(product-test-console PRIVATE
    Qt5::Widgets
    Qt5::Network
    ${LIBDRM_LIBRARIES}
)

install(TARGETS product-test-console RUNTIME DESTINATION bin)
