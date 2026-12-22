# Pester 5 tests for the pure helpers of install.ps1 (dot-sourcing it does not run the installation).
BeforeAll {
    . (Join-Path $PSScriptRoot 'install.ps1')
}

Describe 'Get-ProfileList' {
    It 'maps <Choice>' -ForEach @(
        @{ Choice = 'fast'; Expected = @('fast') }
        @{ Choice = 'quality'; Expected = @('quality') }
        @{ Choice = 'both'; Expected = @('fast', 'quality') }
    ) {
        Get-ProfileList $Choice | Should -Be $Expected
    }
    It 'rejects anything else' {
        { Get-ProfileList 'turbo' } | Should -Throw
    }
}

Describe 'Test-PythonVersionText' {
    It 'accepts <Text>' -ForEach @(@{ Text = 'Python 3.11.9' }, @{ Text = 'Python 3.13.0' }, @{ Text = 'Python 4.0.1' }) {
        Test-PythonVersionText $Text | Should -BeTrue
    }
    It 'rejects <Text>' -ForEach @(@{ Text = 'Python 3.10.12' }, @{ Text = 'Python 2.7.18' }, @{ Text = 'not python' }, @{ Text = '' }) {
        Test-PythonVersionText $Text | Should -BeFalse
    }
}

Describe 'Get-TorchIndex' {
    It 'uses the CUDA build with an NVIDIA GPU' { Get-TorchIndex $true | Should -Match 'cu130$' }
    It 'uses the CPU build without one' { Get-TorchIndex $false | Should -Match '/cpu$' }
}

Describe 'Test-SafePath' {
    It 'accepts ordinary folders' { Test-SafePath 'D:\traductor\modelos' | Should -BeTrue }
    It 'rejects <Path>' -ForEach @(@{ Path = 'D:\100%\m' }, @{ Path = 'D:\a"b' }, @{ Path = "D:\o'brien" }) {
        Test-SafePath $Path | Should -BeFalse
    }
}

Describe 'Test-NeedsPrivateAcl' {
    It 'leaves folders inside the user profile alone' {
        Test-NeedsPrivateAcl 'C:\Users\ana\.manga-lens' 'C:\Users\ana' | Should -BeFalse
        Test-NeedsPrivateAcl 'c:\users\ANA\code\manga-lens' 'C:\Users\ana\' | Should -BeFalse
    }
    It 'protects <Path>' -ForEach @(@{ Path = 'D:\traductor\modelos' }, @{ Path = 'C:\tools\manga-lens' }, @{ Path = 'C:\Users\ana2\x' }) {
        Test-NeedsPrivateAcl $Path 'C:\Users\ana' | Should -BeTrue
    }
}

Describe 'Get-PrivateAclArgumentList' {
    It 'removes inherited rights and grants only the user, SYSTEM and Administrators, by SID' {
        $a = Get-PrivateAclArgumentList 'D:\m' 'S-1-5-21-1-2-3-1001'
        $a[0] | Should -Be 'D:\m'
        $a | Should -Contain '/inheritance:r'
        $a | Should -Contain '*S-1-5-21-1-2-3-1001:(OI)(CI)F'
        $a | Should -Contain '*S-1-5-18:(OI)(CI)F'
        $a | Should -Contain '*S-1-5-32-544:(OI)(CI)F'
        ($a | Where-Object { $_ -match '^\*S-' }).Count | Should -Be 3
    }
}
