cmake_minimum_required(VERSION 3.16)
project(product_test_ui VERSION 1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_AUTOMOC ON)

find_package(Qt5 5.12 REQUIRED COMPONENTS Widgets WebEngineWidgets)

add_executable(product-test-ui main.cpp)
target_link_libraries(product-test-ui PRIVATE
    Qt5::Widgets
    Qt5::WebEngineWidgets
)

install(TARGETS product-test-ui RUNTIME DESTINATION bin)
