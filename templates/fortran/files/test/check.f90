program check
    use {{ident}}, only: add
    implicit none

    if (add(2, 3) /= 5) error stop 'add(2, 3) /= 5'
    if (add(-1, 1) /= 0) error stop 'add(-1, 1) /= 0'
    print '(a)', 'all tests passed'
end program check
