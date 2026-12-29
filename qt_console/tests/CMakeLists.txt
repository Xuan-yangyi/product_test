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

add_executable(test_nav_menu
    test_nav_menu.cpp
    ../ui/nav_menu.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_nav_menu PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_nav_menu PRIVATE Qt5::Widgets Qt5::Test)
add_test(NAME test_nav_menu COMMAND test_nav_menu)
set_tests_properties(test_nav_menu PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_rework_ui
    test_rework_ui.cpp
    ../api_client.cpp
    ../pages/idh_page.cpp
    ../pages/firmware_prepare_dialog.cpp
    ../pages/page_widget.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_rework_ui PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_rework_ui PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_rework_ui COMMAND test_rework_ui)
set_tests_properties(test_rework_ui PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_rework_detail_walkthrough
    test_rework_detail_walkthrough.cpp
    ../api_client.cpp
    ../pages/interface_page.cpp
    ../pages/page_widget.cpp
    ../ui/dialogs.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_rework_detail_walkthrough PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_compile_definitions(test_rework_detail_walkthrough PRIVATE
    PT_REWORK_FIXTURE_DIR="${CMAKE_CURRENT_SOURCE_DIR}/fixtures")
target_link_libraries(test_rework_detail_walkthrough PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_rework_detail_walkthrough COMMAND test_rework_detail_walkthrough)
set_tests_properties(test_rework_detail_walkthrough PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_rework_results_ui
    test_rework_results_ui.cpp
    ../api_client.cpp
    ../pages/results_page.cpp
    ../pages/result_detail_page.cpp
    ../pages/page_widget.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_rework_results_ui PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_rework_results_ui PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_rework_results_ui COMMAND test_rework_results_ui)
set_tests_properties(test_rework_results_ui PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_rework_walkthrough
    test_rework_walkthrough.cpp
    ../api_client.cpp
    ../pages/idh_page.cpp
    ../pages/firmware_prepare_dialog.cpp
    ../pages/interface_page.cpp
    ../pages/page_widget.cpp
    ../ui/dialogs.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_rework_walkthrough PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_rework_walkthrough PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_rework_walkthrough COMMAND test_rework_walkthrough)
set_tests_properties(test_rework_walkthrough PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_interface_resume
    test_interface_resume.cpp
    ../api_client.cpp
    ../pages/interface_page.cpp
    ../pages/page_widget.cpp
    ../ui/dialogs.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_interface_resume PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_interface_resume PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_interface_resume COMMAND test_interface_resume)
set_tests_properties(test_interface_resume PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_action_feedback
    test_action_feedback.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
)
target_include_directories(test_action_feedback PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_action_feedback PRIVATE Qt5::Widgets Qt5::Test)
add_test(NAME test_action_feedback COMMAND test_action_feedback)
set_tests_properties(test_action_feedback PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_platform_shell
    test_platform_shell.cpp
    ../ui/platform_shell_dialog.cpp
    ../ui/shell_audit.cpp
    ../ui/theme.cpp
)
target_include_directories(test_platform_shell PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_platform_shell PRIVATE
    Qt5::Widgets Qt5::Network Qt5::Test PkgConfig::QTERMWIDGET5 util)
add_test(NAME test_platform_shell COMMAND test_platform_shell)
set_tests_properties(test_platform_shell PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_aging_metrics
    test_aging_metrics.cpp
    ../api_client.cpp
    ../pages/aging_page.cpp
    ../pages/page_widget.cpp
    ../ui/charts.cpp
    ../ui/dialogs.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_aging_metrics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_aging_metrics PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_aging_metrics COMMAND test_aging_metrics)
set_tests_properties(test_aging_metrics PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_firmware_delete
    test_firmware_delete.cpp
    ../api_client.cpp
    ../pages/firmware_page.cpp
    ../pages/page_widget.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_firmware_delete PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_firmware_delete PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_firmware_delete COMMAND test_firmware_delete)
set_tests_properties(test_firmware_delete PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_loop_layout
    test_loop_layout.cpp
    ../api_client.cpp
    ../pages/interface_page.cpp
    ../pages/production_page.cpp
    ../pages/page_widget.cpp
    ../ui/dialogs.cpp
    ../ui/theme.cpp
    ../ui/widgets.cpp
    ../ui/crash_guard.cpp
    ../ui/product_line.cpp
)
target_include_directories(test_loop_layout PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_loop_layout PRIVATE Qt5::Widgets Qt5::Network Qt5::Test)
add_test(NAME test_loop_layout COMMAND test_loop_layout)
set_tests_properties(test_loop_layout PROPERTIES
    ENVIRONMENT "QT_QPA_PLATFORM=offscreen")

add_executable(test_crash_guard
    test_crash_guard.cpp
    ../ui/crash_guard.cpp
)
target_include_directories(test_crash_guard PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/..)
target_link_libraries(test_crash_guard PRIVATE Qt5::Core Qt5::Test)
add_test(NAME test_crash_guard COMMAND test_crash_guard)
