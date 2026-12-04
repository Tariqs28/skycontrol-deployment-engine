# AWS basic web server: VPC, public subnet, security group, EC2 instance, S3 bucket
# Sample Terraform configuration for SKY CONTROL testing

terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.region
}

variable "region" {
  type    = string
  default = "eu-central-1"
}

variable "instance_type" {
  type    = string
  default = "t3.micro"
}

variable "ami_id" {
  description = "Ubuntu 22.04 AMI for the chosen region"
  type        = string
  default     = "ami-0123456789abcdef0"
}

resource "aws_vpc" "main" {
  cidr_block = "10.10.0.0/16"
  tags       = { Name = "skycontrol-vpc", ManagedBy = "SKY-CONTROL" }
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.10.1.0/24"
  map_public_ip_on_launch = true
}

resource "aws_security_group" "web" {
  name   = "skycontrol-web-sg"
  vpc_id = aws_vpc.main.id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "web" {
  ami                    = var.ami_id
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.web.id]
  tags                   = { Name = "skycontrol-web", ManagedBy = "SKY-CONTROL" }
}

resource "aws_s3_bucket" "assets" {
  bucket = "skycontrol-assets-example"
}

output "instance_public_ip" {
  value = aws_instance.web.public_ip
}
