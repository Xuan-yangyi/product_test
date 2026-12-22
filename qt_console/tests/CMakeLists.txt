add_executable(test_theme
    test_theme.cpp
    ../ui/theme.cpp
)
target_include_directories(test_theme PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_theme PRIVATE Qt5::Widgets Qt5::Test)
add_test(NAME test_theme COMMAND test_theme)

add_executable(test_api_client
    test_api_client.cpp
    ../api_client.cpp
)
target_include_directories(test_api_client PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_api_client PRIVATE Qt5::Network Qt5::Test)
add_test(NAME test_api_client COMMAND test_api_client)
