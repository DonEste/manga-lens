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
