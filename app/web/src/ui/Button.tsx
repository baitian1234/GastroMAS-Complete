import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react'

export type ButtonVariant = 'primary' | 'secondary' | 'text'

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  children: ReactNode
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = 'secondary', className = '', children, ...props },
  ref,
) {
  return (
    <button
      className={`button button--${variant} ${className}`.trim()}
      ref={ref}
      type="button"
      {...props}
    >
      {children}
    </button>
  )
})
