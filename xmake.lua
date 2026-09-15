set_xmakever("2.8.5")
add_rules("mode.debug", "mode.release")

add_requires("gtest", "cryptopp", "fmt", "openssl3")

target("microecc")
    set_kind("static")
    set_languages("c99")
    add_files("uECC.c")
    add_includedirs(".", {public = true})
    add_headerfiles("uECC.h", "uECC_vli.h", "types.h")
    if is_plat("windows", "mingw") then
        add_syslinks("advapi32", {public = true})
    end
target_end()

-- Enable the optional VLI API only in the regression-test library.
target("microecc_vli_tests")
    set_default(false)
    set_kind("static")
    set_languages("c99")
    add_files("uECC.c")
    add_includedirs(".", {public = true})
    add_defines("uECC_ENABLE_VLI_API=1", {public = true})
    if is_plat("windows", "mingw") then
        add_syslinks("advapi32", {public = true})
    end
target_end()

for _, file in ipairs(table.join(os.files("test/**.c"), os.files("test/**.cc"))) do
    local target_prefix = "uecc_test_"
    local relative_path = path.relative(file, "test")
    local relative_dir  = path.directory(relative_path)
    local target_suffix = (relative_dir ~= "." and relative_dir:gsub("[/\\]", "_") or "")
    local basename      = path.basename(file)
    local target_name   = target_prefix .. (target_suffix ~= "" and target_suffix .. "_" or "") .. basename

    target(target_name)
        set_default(false)
        set_kind("binary")
        if relative_path == "edge_cases.cc" then
            add_deps("microecc_vli_tests")
        else
            add_deps("microecc")
        end
        add_files(file)
        add_includedirs("test")

        if path.extension(file) == ".cc" then
            set_languages("cxxlatest")
            add_packages("gtest")
            if relative_path == "interoperability.cc" then
                add_packages("cryptopp", "fmt")
            elseif relative_path == "edge_cases.cc" then
                add_packages("cryptopp")
            elseif relative_path == "openssl_interop.cc" then
                add_packages("openssl3", "fmt")
            end
            add_tests(basename, {realtime_output = false, run_timeout = 120 * 1000})
        else
            set_languages("c99")
            -- Some upstream tests report failures without a nonzero exit code.
            add_tests(basename, {realtime_output = false, run_timeout = 120 * 1000,
                                fail_outputs = {".*[Ff][Aa][Ii][Ll].*", ".*not identical.*"}})
        end
    target_end()
end
