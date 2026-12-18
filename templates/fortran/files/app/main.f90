program main
    use {{ident}}, only: add
    implicit none

    print '(a, i0)', 'Hello from {{name}}! 2 + 3 = ', add(2, 3)
end program main
